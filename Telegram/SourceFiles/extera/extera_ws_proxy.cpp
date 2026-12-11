#include "extera/extera_ws_proxy.h"

#include "extera/extera_config.h"
#include "core/application.h"
#include "core/core_settings.h"
#include "mtproto/facade.h"
#include "mtproto/mtproto_proxy_data.h"
#include "base/timer.h"
#include "logs.h"

#include <atomic>
#include <algorithm>
#include <QtCore/QDir>
#include <QtCore/QFileInfo>
#include <QtCore/QFile>
#include <QtCore/QPointer>
#include <QtCore/QProcess>
#include <QtCore/QRandomGenerator>
#include <QtNetwork/QNetworkAccessManager>
#include <QtNetwork/QNetworkProxy>
#include <QtNetwork/QNetworkProxyFactory>
#include <QtNetwork/QNetworkRequest>
#include <QtNetwork/QTcpServer>

namespace Extera::WsProxy {
namespace {

constexpr auto kDefaultPort = 1443;
constexpr auto kPortAttempts = 20;
constexpr auto kRestartDelay = crl::time(3000);
// A single DC configuration error does not mean that all active tunnels failed.
// Give new routes time to connect before replacing the process and its streams.
constexpr auto kRestartCooldown = crl::time(60000);
constexpr auto kMaxRestarts = 5;
constexpr auto kMinimumAutoRetryDelay = 5000;
constexpr auto kMaximumAutoRetryDelay = 60000;

std::atomic<bool> gProxyActive{ false };
std::atomic<int> gProxyPort{ kDefaultPort };

struct State {
	QPointer<QProcess> process;
	MTP::ProxyData proxy;
	std::unique_ptr<base::Timer> restartTimer;
	std::unique_ptr<base::Timer> autoTimer;
	std::unique_ptr<base::Timer> autoFallbackTimer;
	crl::time nextAutoAttemptAt = 0;
	crl::time lastRestartAt = 0;
	uint64 autoAttempt = 0;
	uint64 autoFallbackAttempt = 0;
	int restarts = 0;
	bool stopping = false;
	bool isConnected = false;
	rpl::lifetime settingsLifetime;

	~State() {
		if (process && !QCoreApplication::closingDown()) {
			if (process->state() != QProcess::NotRunning) {
				process->kill();
				process->waitForFinished(500);
			}
		}
	}
};

State &Instance() {
        static State result;
        static const bool connected = [] {
                if (qApp) {
                        QObject::connect(qApp, &QCoreApplication::aboutToQuit, [] {
                                Stop();
                                auto &st = Instance();
                                st.restartTimer.reset();
                                st.autoTimer.reset();
                                st.autoFallbackTimer.reset();
                        });
                }
                return true;
        }();
        return result;
}

[[nodiscard]] int ConfiguredAutoTimeout() {
	return std::clamp(
		Extera::Int(u"ws_proxy_auto_timeout_ms"_q),
		1000,
		kMaximumAutoRetryDelay);
}

[[nodiscard]] crl::time ConfiguredAutoRetryDelay() {
	// Avoid a tight retry loop when the direct connection and the bypass are
	// both unavailable. The setting still controls the next retry, bounded to
	// the same 5..60 second window as the retry policy.
	return crl::time(std::clamp(
		ConfiguredAutoTimeout(),
		kMinimumAutoRetryDelay,
		kMaximumAutoRetryDelay));
}

[[nodiscard]] QString NativeBinary() {
#ifdef Q_OS_WIN
	const auto names = { u"oxWsProxy.exe"_q, u"ox_ws_proxy.exe"_q };
#else
	const auto names = { u"oxWsProxy"_q, u"ox_ws_proxy"_q };
#endif
	for (const auto &name : names) {
		for (const auto &cand : {
			cExeDir() + u"Telegram/SourceFiles/extera/rust/ox_ws_proxy_v2/target/release/"_q + name,
			cWorkingDir() + u"Telegram/SourceFiles/extera/rust/ox_ws_proxy_v2/target/release/"_q + name,
			cExeDir() + name,
			cWorkingDir() + name,
			cExeDir() + u"proxy/"_q + name,
			cWorkingDir() + u"proxy/"_q + name,
			cExeDir() + u"Telegram/SourceFiles/extera/rust/ox_ws_proxy/target/release/"_q + name,
			cWorkingDir() + u"Telegram/SourceFiles/extera/rust/ox_ws_proxy/target/release/"_q + name,
		}) {
			const auto info = QFileInfo(cand);
			if (info.isFile() && info.size() > 0) {
				return cand;
			}
		}
	}
	return QString();
}

[[nodiscard]] QString Secret() {
	auto secret = Extera::String(u"ws_proxy_secret"_q);
	if (secret.size() != 32) {
		auto bytes = QByteArray(16, Qt::Uninitialized);
		QRandomGenerator::system()->fillRange(
			reinterpret_cast<quint32*>(bytes.data()),
			bytes.size() / int(sizeof(quint32)));
		secret = QString::fromLatin1(bytes.toHex());
		Extera::Config::Instance().setString(u"ws_proxy_secret"_q, secret);
	}
	return secret;
}

[[nodiscard]] bool PortFree(int port) {
	auto server = QTcpServer();
	return server.listen(QHostAddress::LocalHost, port);
}

[[nodiscard]] int ChoosePort() {
	const auto saved = Extera::Int(u"ws_proxy_port"_q);
	const auto start = saved ? saved : kDefaultPort;
	for (auto i = 0; i != kPortAttempts; ++i) {
		if (PortFree(start + i)) {
			Extera::Config::Instance().setInt(u"ws_proxy_port"_q, start + i);
			return start + i;
		}
	}
	return start;
}

void Launch();

void ScheduleRestart() {
	auto &state = Instance();
	if (state.stopping || !Enabled()) {
		return;
	}
	if (state.restarts >= kMaxRestarts) {
		// Give up on the bypass and fall back to a direct connection instead
		// of leaving the client with a dead 127.0.0.1 proxy selected.
		LOG(("oxWsProxy: giving up after %1 restarts, retrying later").arg(
			kMaxRestarts));
		state.nextAutoAttemptAt = crl::now() + ConfiguredAutoRetryDelay();
		if (Enabled()) {
			SetEnabled(false);
		}
		if (Extera::Bool(u"ws_proxy_auto"_q)) {
			StartAutoTimer();
		}
		return;
	}
	++state.restarts;
	if (!state.restartTimer) {
		state.restartTimer = std::make_unique<base::Timer>([] { Launch(); });
	}
	state.restartTimer->callOnce(kRestartDelay);
}

void Launch() {
	auto &state = Instance();
	if (state.process) {
		return;
	}
	const auto nativeBin = NativeBinary();
	if (nativeBin.isEmpty()) {
		return;
	}
	const auto logDir = cWorkingDir();
	QDir().mkpath(logDir);
	const auto logFile = logDir + u"ox_ws_proxy.log"_q;
	if (!Logs::PreservePreviousLog(logFile)) {
		return;
	}
	// Older builds wrote this name. Preserve it too if it is still present in
	// the working directory, while the new child continues using ox_ws_proxy.log.
	if (!Logs::PreservePreviousLog(logDir + u"tg_ws_proxy.log"_q)) {
		LOG(("oxWsProxy: could not archive legacy tg_ws_proxy.log"));
	}
	state.stopping = false;
	state.lastRestartAt = crl::now();
	CleanOurProxies();
	const auto port = ChoosePort();
	gProxyPort.store(port, std::memory_order_relaxed);
	gProxyActive.store(true, std::memory_order_release);
	const auto secret = Secret();
	state.proxy = MTP::ProxyData();
	state.proxy.type = MTP::ProxyData::Type::Mtproto;
	state.proxy.host = u"127.0.0.1"_q;
	state.proxy.port = uint32(port);
	state.proxy.password = u"dd"_q + secret;

	auto &settings = Core::App().settings().proxy();
	if (settings.indexInList(state.proxy) < 0) {
		settings.addToList(state.proxy);
	}
	Core::App().setCurrentProxy(
		state.proxy,
		MTP::ProxyData::Settings::Enabled);
	Core::App().saveSettings();

	const auto process = new QProcess(qApp);
	state.process = process;

	process->setWorkingDirectory(QFileInfo(nativeBin).absolutePath());
	process->setProgram(nativeBin);
	process->setArguments({
		u"--parent-pid"_q,
		QString::number(QCoreApplication::applicationPid()),
		u"--port"_q,
		QString::number(port),
		u"--secret"_q,
		secret,
		u"--log-file"_q,
		logFile,
	});
	process->setStandardOutputFile(QProcess::nullDevice());
	process->setStandardErrorFile(QProcess::nullDevice());
	QObject::connect(process, &QProcess::started, [=] {
		auto &settings = Core::App().settings().proxy();
		if (settings.indexInList(Instance().proxy) < 0) {
			settings.addToList(Instance().proxy);
		}
		Core::App().setCurrentProxy(
			Instance().proxy,
			MTP::ProxyData::Settings::Enabled);
	});
	QObject::connect(
		process,
		&QProcess::finished,
		[=](int, QProcess::ExitStatus) {
			auto &state = Instance();
			if (state.process == process) {
				state.process = nullptr;
				process->deleteLater();
				ScheduleRestart();
			}
		});
	QObject::connect(
		process,
		&QProcess::errorOccurred,
		[=](QProcess::ProcessError error) {
			if (error != QProcess::FailedToStart) {
				return;
			}
			auto &state = Instance();
			if (state.process == process) {
				state.process = nullptr;
				process->deleteLater();
				gProxyActive.store(false, std::memory_order_release);
				LOG(("oxWsProxy: process failed to start: %1").arg(process->errorString()));
				auto &settings = Core::App().settings().proxy();
				if (settings.isEnabled() && IsOurs(settings.selected())) {
					Core::App().setCurrentProxy(MTP::ProxyData(), MTP::ProxyData::Settings::Disabled);
				}
				ScheduleRestart();
			}
		});
	process->start();
	process->waitForStarted(300);
}

} // namespace

bool Available() {
	return !NativeBinary().isEmpty();
}

bool Enabled() {
	return Available() && Extera::Bool(u"ws_proxy"_q);
}

QString Version() {
	return u"1.11.4"_q;
}

int Port() {
	const auto &state = Instance();
	if (state.process && state.proxy.port > 0) {
		return int(state.proxy.port);
	}
	const auto saved = Extera::Int(u"ws_proxy_port"_q);
	return saved ? saved : kDefaultPort;
}

QString CurrentEndpoint() {
	return u"127.0.0.1:"_q + QString::number(Port());
}

rpl::producer<QString> statusTextValue() {
	return Extera::Config::Instance().boolChanges(u"ws_proxy"_q)
		| rpl::map([](bool enabled) {
			if (!Available()) {
				return u"Недоступен"_q;
			}
			return enabled
				? (u"Включен ("_q + CurrentEndpoint() + u")"_q)
				: u"Отключен"_q;
		});
}

bool IsOurs(const MTP::ProxyData &proxy) {
	return proxy.type == MTP::ProxyData::Type::Mtproto
		&& (proxy.host == u"127.0.0.1"_q || proxy.host == u"localhost"_q)
		&& proxy.password.endsWith(Secret());
}

void CleanOurProxies() {
	auto &settings = Core::App().settings().proxy();
	const auto list = settings.list();
	auto changed = false;
	for (const auto &p : list) {
		if (IsOurs(p)) {
			if (settings.removeFromList(p)) {
				changed = true;
			}
		}
	}
	if (changed) {
		Core::App().saveSettings();
	}
}

void Start() {
	static const auto watching = [] {
		Config::Instance().changes(
		) | rpl::filter([](const QString &key) {
			return key == u"ws_proxy_auto"_q || key == u"ws_proxy_auto_timeout_ms"_q;
		}) | rpl::on_next([](const QString &key) {
			auto &state = Instance();
			if (key == u"ws_proxy_auto_timeout_ms"_q
				&& state.nextAutoAttemptAt > crl::now()) {
				state.nextAutoAttemptAt = crl::now()
					+ ConfiguredAutoRetryDelay();
			} else if (key == u"ws_proxy_auto"_q
				&& !Extera::Bool(u"ws_proxy_auto"_q)) {
				state.nextAutoAttemptAt = 0;
			}
			if (state.autoTimer) {
				state.autoTimer->cancel();
			}
			StartAutoTimer();
		}, Instance().settingsLifetime);
		return true;
	}();
	if (Enabled()) {
		Instance().restarts = 0;
		Launch();
	}
}

void Stop() {
	auto &state = Instance();
	state.stopping = true;
	gProxyActive.store(false, std::memory_order_release);
	++state.autoAttempt;
	state.autoFallbackAttempt = 0;
	if (state.autoTimer) {
		state.autoTimer->cancel();
	}
	if (state.autoFallbackTimer) {
		state.autoFallbackTimer->cancel();
	}
	if (state.restartTimer) {
		state.restartTimer->cancel();
	}
	if (const auto process = base::take(state.process)) {
		process->kill();
		process->waitForFinished(1000);
		process->deleteLater();
	}
	if (!Core::IsAppLaunched()) {
		return;
	}
	auto &settings = Core::App().settings().proxy();
	if (IsOurs(settings.selected())) {
		Core::App().setCurrentProxy(
			MTP::ProxyData(),
			MTP::ProxyData::Settings::Disabled);
	}
	CleanOurProxies();
	Core::App().saveSettings();
}

void Restart() {
	auto &state = Instance();
	if (!Available()) {
		return;
	}
	const auto &settings = Core::App().settings().proxy();
	if (settings.isEnabled() && !IsOurs(settings.selected())) {
		return;
	}
	// A secondary DC can fail its configuration request while the main session
	// is connected. Keep that session and its live tunnels intact.
	if (state.isConnected && state.process
		&& state.process->state() == QProcess::Running) {
		return;
	}
	const auto now = crl::now();
	if (state.process
		&& state.process->state() != QProcess::NotRunning
		&& state.lastRestartAt > 0
		&& (now - state.lastRestartAt) < kRestartCooldown) {
		return;
	}
	state.lastRestartAt = now;
	state.stopping = false;
	state.restarts = 0;
	++state.autoAttempt;
	state.autoFallbackAttempt = 0;
	if (state.restartTimer) {
		state.restartTimer->cancel();
	}
	if (state.autoFallbackTimer) {
		state.autoFallbackTimer->cancel();
	}
	if (const auto process = base::take(state.process)) {
		if (process->state() != QProcess::NotRunning) {
			process->terminate();
			if (!process->waitForFinished(500)) {
				process->kill();
				process->waitForFinished(500);
			}
		}
		process->deleteLater();
	}
	Launch();
}

void StartAutoTimer() {
	auto &state = Instance();
	if (state.isConnected
		|| Enabled()
		|| !Available()
		|| !Extera::Bool(u"ws_proxy_auto"_q)) {
		return;
	}
	const auto &proxySettings = Core::App().settings().proxy();
	if (proxySettings.isEnabled() && !IsOurs(proxySettings.selected())) {
		// Never replace an explicitly selected external proxy.
		return;
	}
	if (!state.autoTimer) {
		state.autoTimer = std::make_unique<base::Timer>([] {
			auto &state = Instance();
			const auto &settings = Core::App().settings().proxy();
			if (!state.isConnected && !Enabled() && Available()
				&& Extera::Bool(u"ws_proxy_auto"_q)
				&& (!settings.isEnabled() || IsOurs(settings.selected()))) {
				SetEnabled(true);
				if (!state.autoFallbackTimer) {
					state.autoFallbackTimer = std::make_unique<base::Timer>([] {
						auto &state = Instance();
						if (state.isConnected
							|| !Enabled()
							|| state.autoFallbackAttempt
								!= state.autoAttempt) {
							return;
						}
						LOG(("oxWsProxy: automatic bypass did not connect in 30s; retry direct connection"));
						state.nextAutoAttemptAt = crl::now()
							+ ConfiguredAutoRetryDelay();
						SetEnabled(false);
					});
				}
				state.autoFallbackAttempt = ++state.autoAttempt;
				state.autoFallbackTimer->callOnce(30000);
			}
		});
	}
	if (!state.autoTimer->isActive()) {
		const auto configured = ConfiguredAutoTimeout();
		state.autoTimer->callOnce(std::max(crl::time(configured), state.nextAutoAttemptAt - crl::now()));
	}
}

void HandleConnectionState(int32 connectionState) {
	auto &state = Instance();
	if (connectionState == MTP::ConnectedState) {
		state.isConnected = true;
		state.restarts = 0;
		state.nextAutoAttemptAt = 0;
		state.autoFallbackAttempt = 0;
		if (state.autoTimer) {
			state.autoTimer->cancel();
		}
		if (state.autoFallbackTimer) {
			state.autoFallbackTimer->cancel();
		}
		return;
	}
	state.isConnected = false;
	if (!Enabled() && Extera::Bool(u"ws_proxy_auto"_q)) {
		StartAutoTimer();
	}
}

bool AlwaysDirectHost(const QString &host) {
	const auto value = host.toLower();
	const auto matches = [&](QStringView domain) {
		return value == domain
			|| (value.endsWith(domain)
				&& value.size() > domain.size()
				&& value[value.size() - domain.size() - 1] == QChar('.'));
	};
	return matches(u"github.com")
		|| matches(u"githubusercontent.com")
		|| matches(u"github.io")
		|| matches(u"exteragram.app");
}

namespace {

// Per-manager proxy: the local WebSocket proxy (or none) for every host
// except GitHub / exteraGram, which always go directly.
class ManagerProxyFactory final : public QNetworkProxyFactory {
public:
	explicit ManagerProxyFactory(QNetworkProxy proxy)
	: _proxy(std::move(proxy)) {
	}

	QList<QNetworkProxy> queryProxy(const QNetworkProxyQuery &query) override {
		if (AlwaysDirectHost(query.peerHostName())) {
			return { QNetworkProxy(QNetworkProxy::NoProxy) };
		}
		return { _proxy };
	}

private:
	const QNetworkProxy _proxy;

};

} // namespace

void ApplyHttpProxy(QNetworkAccessManager *manager) {
	if (!manager) {
		return;
	}
	auto proxy = QNetworkProxy(QNetworkProxy::NoProxy);
	if (Core::IsAppLaunched()) {
		const auto &settings = Core::App().settings().proxy();
		if (gProxyActive.load(std::memory_order_acquire)
			&& settings.isEnabled() && IsOurs(settings.selected())) {
			proxy = QNetworkProxy(
				QNetworkProxy::HttpProxy,
				u"127.0.0.1"_q,
				quint16(gProxyPort.load(std::memory_order_relaxed)));
		}
	}
	// The manager owns the factory and replaces the previous one.
	manager->setProxyFactory(new ManagerProxyFactory(std::move(proxy)));
}

void PrepareFrontedRequest(QNetworkRequest &request) {
	if (!gProxyActive.load(std::memory_order_acquire)) {
		return;
	}
	auto url = request.url();
	const auto host = url.host().toLower();
	if (host.isEmpty()
		|| host == u"127.0.0.1"_q
		|| host == u"localhost"_q
		|| AlwaysDirectHost(host)) {
		return;
	}
}

void SetEnabled(bool enabled) {
	Extera::Config::Instance().setBool(u"ws_proxy"_q, enabled);
	if (enabled) {
		auto &state = Instance();
		if (state.autoTimer) {
			state.autoTimer->cancel();
		}
		state.restarts = 0;
		Launch();
	} else {
		Stop();
	}
}

} // namespace Extera::WsProxy
