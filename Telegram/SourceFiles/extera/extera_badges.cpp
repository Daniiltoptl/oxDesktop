#include "extera/extera_badges.h"

#include "extera/extera_ws_proxy.h"
#include "data/data_changes.h"
#include "data/data_peer.h"
#include "data/data_session.h"
#include "data/data_user.h"
#include "main/main_session.h"
#include "settings.h"
#include "version_generated.h"

#include <base/flat_set.h>
#include <QtCore/QDir>
#include <QtCore/QDateTime>
#include <QtCore/QFile>
#include <QtCore/QFileInfo>
#include <QtCore/QJsonArray>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QTimer>
#include <QtNetwork/QNetworkAccessManager>
#include <QtNetwork/QNetworkProxy>
#include <QtNetwork/QNetworkReply>
#include <QtNetwork/QNetworkRequest>

#ifdef Q_OS_WIN
#pragma comment(lib, "dnsapi.lib")
#endif

namespace Extera {
namespace {

constexpr auto kDeveloperEmoji = DocumentId(5303396278179210513ULL);
constexpr auto kOfficialEmoji = DocumentId(5197557379083804570ULL);
constexpr auto kExteraEmoji = DocumentId(5391059537102927631ULL);
constexpr auto kBughelperEmoji = DocumentId(5258023599419171861ULL);
constexpr auto kDonorEmoji = DocumentId(5258079378159453410ULL);
constexpr auto kTrustedEmoji = DocumentId(5364174510708764528ULL);
constexpr auto kCustomEmoji = DocumentId(5181822667610655083ULL);
constexpr auto kRefreshInterval = 60 * 60 * 1000;

enum class ProfileSource {
	Unknown,
	OxDesktop,
	ExteraGram,
	Cache,
};

struct Profile {
	uint64 id = 0;
	QString type;
	QString status;
	DocumentId badgeDocumentId = 0;
	QString badgeText;
	int number = 0;
	bool canChangeBadge = false;
	ProfileSource source = ProfileSource::Unknown;
};

struct ProfilesState {
	base::flat_map<uint64, Profile> items;
	base::flat_set<uint64> requestedIds;
	base::flat_map<uint64, qint64> nextProfileAttempt;
	base::flat_map<PeerData*, Fn<void()>> peerWatchers;
	std::vector<TrustedSource> trustedSources;
	base::flat_set<QString> trustedHashes;
	int64 lastSyncTimestamp = 0;
	QByteArray badgesEtag;
	QByteArray hashesEtag;
	QNetworkAccessManager *manager = nullptr;
};

ProfilesState &State() {
	static auto result = ProfilesState();
	return result;
}

void NotifyBadgeChanges() {
	auto callbacks = std::vector<Fn<void()>>();
	for (const auto &[peer, notify] : State().peerWatchers) {
		callbacks.push_back(notify);
	}
	for (const auto &notify : callbacks) {
		notify();
	}
}

[[nodiscard]] QString CachePath() {
	return cWorkingDir() + u"tdata/ox_profiles.json"_q;
}

[[nodiscard]] QString LegacyProfilesPath() {
	return cWorkingDir() + u"tdata/extera_profiles.json"_q;
}

[[nodiscard]] QString LegacyBadgesPath() {
	return cWorkingDir() + u"tdata/extera_badges.json"_q;
}

[[nodiscard]] uint64 ReadId(const QJsonValue &value) {
	return value.isString()
		? value.toString().toULongLong()
		: uint64(value.toInteger());
}

[[nodiscard]] uint64 BareId(not_null<PeerData*> peer) {
	return uint64(peerToBareMTPInt(peer->id).v);
}

[[nodiscard]] ProfileSource ReadProfileSource(
		const QJsonObject &obj,
		ProfileSource fallback) {
	if (fallback != ProfileSource::Cache) {
		return fallback;
	}
	const auto source = obj.value(u"source"_q).toString();
	return (source == u"oxdesktop"_q)
		? ProfileSource::OxDesktop
		: (source == u"exteragram"_q)
		? ProfileSource::ExteraGram
		: ProfileSource::Unknown;
}

[[nodiscard]] QString ProfileSourceName(ProfileSource source) {
	switch (source) {
	case ProfileSource::OxDesktop: return u"oxdesktop"_q;
	case ProfileSource::ExteraGram: return u"exteragram"_q;
	case ProfileSource::Unknown:
	case ProfileSource::Cache: return u"unknown"_q;
	}
	Unexpected("ProfileSource value");
}

bool ApplySingleProfile(const QJsonObject &obj, ProfileSource source) {
	const auto id = ReadId(obj.value(u"id"_q));
	if (!id) {
		return false;
	}
	auto &state = State();
	const auto incomingType = obj.value(u"type"_q).toString().toUpper();
	if (const auto i = state.items.find(id); i != state.items.end()
		&& (incomingType == u"USER"_q || incomingType == u"CHAT"_q)
		&& !i->second.type.isEmpty()
		&& i->second.type.compare(u"USER"_q, Qt::CaseInsensitive) != 0
		&& i->second.type.compare(u"CHAT"_q, Qt::CaseInsensitive) != 0) {
		// A user can belong to both registries. Keep the oxDesktop role and number
		// rather than replacing them with an unrelated ExteraGram profile.
		return true;
	}
	if (state.items.contains(id) && state.items[id].status == u"OWNER"_q) {
		auto &existing = state.items[id];
		if (source != ProfileSource::Cache) {
			existing.source = source;
		}
		if (obj.contains(u"number"_q)) {
			existing.number = obj.value(u"number"_q).toInt();
		}
		if (obj.contains(u"badge"_q)) {
			const auto badgeObj = obj.value(u"badge"_q).toObject();
			const auto docId = DocumentId(ReadId(badgeObj.value(u"documentId"_q)));
			if (docId != 0) {
				existing.badgeDocumentId = docId;
			}
			const auto text = badgeObj.value(u"text"_q).toString();
			if (!text.isEmpty()) {
				existing.badgeText = text;
			}
		}
		return true;
	}

	Profile profile;
	profile.id = id;
	profile.type = obj.value(u"type"_q).toString();
	profile.status = obj.value(u"status"_q).toString().toUpper();
	profile.number = obj.value(u"number"_q).toInt();
	profile.canChangeBadge = obj.value(u"canChangeBadge"_q).toBool();
	profile.source = ReadProfileSource(obj, source);
	if (obj.contains(u"badge"_q)) {
		const auto badgeObj = obj.value(u"badge"_q).toObject();
		profile.badgeDocumentId = DocumentId(
			ReadId(badgeObj.value(u"documentId"_q)));
		profile.badgeText = badgeObj.value(u"text"_q).toString();
	}
	if (!profile.badgeDocumentId && !profile.badgeText.isEmpty()
		&& (incomingType == u"USER"_q || incomingType == u"CHAT"_q)) {
		// A custom caption does not require a custom emoji in ExteraGram.
		// Render its default arrow without inventing a supporter role.
		profile.badgeDocumentId = kExteraEmoji;
	}
	if (profile.badgeDocumentId == 0) {
		if (profile.type.compare(u"extera"_q, Qt::CaseInsensitive) == 0) {
			profile.badgeDocumentId = kExteraEmoji;
		}
	}
	state.items[id] = std::move(profile);
	return true;
}

bool ApplyProfiles(const QByteArray &bytes, ProfileSource source) {
	const auto document = QJsonDocument::fromJson(bytes);
	QJsonArray array;
	auto &state = State();

	if (document.isObject()) {
		const auto rootObj = document.object();
		if (rootObj.contains(u"id"_q)
			&& (rootObj.contains(u"status"_q) || rootObj.contains(u"badge"_q) || rootObj.contains(u"number"_q))) {
			return ApplySingleProfile(rootObj, source);
		}
		if (rootObj.contains(u"trusted"_q)) {
			auto list = std::vector<TrustedSource>();
			for (const auto &entry : rootObj.value(u"trusted"_q).toArray()) {
				const auto obj = entry.toObject();
				const auto id = ReadId(obj.value(u"id"_q));
				const auto username = obj.value(u"username"_q).toString();
				if (id != 0 || !username.isEmpty()) {
					list.push_back({ .id = id, .username = username });
				}
			}
			// A complete oxDesktop registry is authoritative, including an empty
			// trusted-source list. Incremental API/cache data must not erase it.
			if (!list.empty() || source == ProfileSource::OxDesktop) {
				state.trustedSources = std::move(list);
			}
		}

		if (rootObj.contains(u"users"_q) || rootObj.contains(u"channels"_q)) {
			if (source == ProfileSource::OxDesktop) {
				// Only records explicitly tagged as our own are reconciled here.
				// ExteraGram can use overlapping role names in its API/cache.
				auto currentIds = base::flat_set<uint64>();
				for (const auto &entry : rootObj.value(u"users"_q).toArray()) {
					const auto id = ReadId(entry.toObject().value(u"id"_q));
					if (id) currentIds.insert(id);
				}
				for (const auto &entry : rootObj.value(u"channels"_q).toArray()) {
					const auto id = ReadId(entry.toObject().value(u"id"_q));
					if (id) currentIds.insert(id);
				}
				for (auto i = state.items.begin(); i != state.items.end();) {
					if (i->second.source == ProfileSource::OxDesktop
						&& !currentIds.contains(i->first)) {
						i = state.items.erase(i);
					} else {
						++i;
					}
				}
			}
			auto typesMap = base::flat_map<QString, DocumentId>();
			if (rootObj.contains(u"types"_q)) {
				const auto typesObj = rootObj.value(u"types"_q).toObject();
				for (auto it = typesObj.begin(); it != typesObj.end(); ++it) {
					if (it.value().isObject()) {
						const auto tObj = it.value().toObject();
						typesMap[it.key()] = DocumentId(ReadId(tObj.value(u"emoji"_q)));
					}
				}
			}
			auto parseList = [&](const QJsonArray &list) {
				for (const auto &entry : list) {
					const auto obj = entry.toObject();
					const auto id = ReadId(obj.value(u"id"_q));
					if (!id) continue;
					const auto incomingType = obj.value(u"type"_q)
						.toString().toUpper();
					if (const auto i = state.items.find(id);
						i != state.items.end()
						&& (incomingType == u"USER"_q
							|| incomingType == u"CHAT"_q)
						&& !i->second.type.isEmpty()
						&& i->second.type.compare(
							u"USER"_q,
							Qt::CaseInsensitive) != 0
						&& i->second.type.compare(
							u"CHAT"_q,
							Qt::CaseInsensitive) != 0) {
						// The ExteraGram registry also lists users/chats that have an
						// oxDesktop role. Do not let its generic entry replace ours.
						continue;
					}
					Profile p;
					p.id = id;
					p.type = obj.value(u"type"_q).toString();
					p.status = p.type.toUpper();
					p.badgeText = obj.value(u"text"_q).toString();
					p.number = obj.value(u"number"_q).toInt();
					p.source = source;
					if (obj.contains(u"emoji"_q)) {
						p.badgeDocumentId = DocumentId(ReadId(obj.value(u"emoji"_q)));
					} else if (typesMap.contains(p.type)) {
						p.badgeDocumentId = typesMap[p.type];
					}
					state.items[id] = std::move(p);
				}
			};
			if (rootObj.contains(u"users"_q)) {
				parseList(rootObj.value(u"users"_q).toArray());
			}
			if (rootObj.contains(u"channels"_q)) {
				parseList(rootObj.value(u"channels"_q).toArray());
			}
			return true;
		} else if (rootObj.contains(u"profiles"_q)) {
			array = rootObj.value(u"profiles"_q).toArray();
		} else if (rootObj.contains(u"id"_q)
			|| rootObj.contains(u"status"_q)
			|| rootObj.contains(u"type"_q)) {
			array.append(rootObj);
		}
	} else if (document.isArray()) {
		array = document.array();
	}

	if (array.isEmpty() && !document.isArray()) {
		return false;
	}

	for (const auto &entry : array) {
		ApplySingleProfile(entry.toObject(), source);
	}
	return true;
}

void SaveToCache() {
	const auto &state = State();
	auto array = QJsonArray();
	for (const auto &[id, profile] : state.items) {
		auto obj = QJsonObject{
			{ u"id"_q, QString::number(profile.id) },
			{ u"type"_q, profile.type },
			{ u"status"_q, profile.status },
			{ u"number"_q, profile.number },
			{ u"canChangeBadge"_q, profile.canChangeBadge },
			{ u"source"_q, ProfileSourceName(profile.source) },
		};
		if (profile.badgeDocumentId || !profile.badgeText.isEmpty()) {
			obj.insert(u"badge"_q, QJsonObject{
				{ u"documentId"_q, QString::number(profile.badgeDocumentId) },
				{ u"text"_q, profile.badgeText },
			});
		}
		array.append(std::move(obj));
	}
	const auto path = CachePath();
	QDir().mkpath(QFileInfo(path).absolutePath());
	auto file = QFile(path);
	if (file.open(QIODevice::WriteOnly)) {
		file.write(QJsonDocument(array).toJson(QJsonDocument::Compact));
	}
}

void ScheduleSaveToCache() {
	static const auto timer = [] {
		const auto result = new QTimer(qApp);
		result->setSingleShot(true);
		QObject::connect(result, &QTimer::timeout, [] { SaveToCache(); });
		return result;
	}();
	timer->start(2000);
}

void ApplyTrustedHashes(const QByteArray &bytes) {
	const auto doc = QJsonDocument::fromJson(bytes);
	if (!doc.isObject()) {
		return;
	}
	auto &state = State();
	const auto array = doc.object().value(u"hashes"_q).toArray();
	for (const auto &entry : array) {
		const auto hash = entry.toObject().value(u"sha256"_q).toString().toLower();
		if (!hash.isEmpty()) {
			state.trustedHashes.insert(hash);
		}
	}
}

template <typename OnData>
void FetchJsonWithEtag(
		not_null<QNetworkAccessManager*> manager,
		const QString &url,
		QByteArray *etagStorage,
		OnData &&onData) {
	auto request = QNetworkRequest(QUrl(url));
	request.setRawHeader("User-Agent", "oxDesktop/" APP_VERSION);
	request.setRawHeader("Accept", "application/json");
	if (etagStorage && !etagStorage->isEmpty()) {
		request.setRawHeader("If-None-Match", *etagStorage);
	}
	request.setTransferTimeout(10000);
	const auto reply = manager->get(request);
	QObject::connect(reply, &QNetworkReply::finished, [=, onData = std::forward<OnData>(onData)]() mutable {
		reply->deleteLater();
		const auto code = reply->attribute(
			QNetworkRequest::HttpStatusCodeAttribute).toInt();
		if (code == 304) {
			return;
		}
		if (reply->error() == QNetworkReply::NoError) {
			const auto etag = reply->rawHeader("ETag");
			if (etagStorage && !etag.isEmpty()) {
				*etagStorage = etag;
			}
			onData(reply->readAll());
		}
	});
}

void RefreshProfiles(QNetworkAccessManager *manager) {
	Extera::WsProxy::ApplyHttpProxy(manager);
	FetchJsonWithEtag(
		manager,
		u"https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/badges.json"_q,
		&State().badgesEtag,
		[](const QByteArray &bytes) {
			if (ApplyProfiles(bytes, ProfileSource::OxDesktop)) {
				ScheduleSaveToCache();
				NotifyBadgeChanges();
			}
		});
	FetchJsonWithEtag(
		manager,
		u"https://raw.githubusercontent.com/nanodevmc/oxDesktop/main/trusted_hashes.json"_q,
		&State().hashesEtag,
		[](const QByteArray &bytes) {
			ApplyTrustedHashes(bytes);
		});
	FetchJsonWithEtag(
		manager,
		u"https://api.exteragram.app/api/v1/profiles"_q,
		nullptr,
		[](const QByteArray &bytes) {
			if (ApplyProfiles(bytes, ProfileSource::ExteraGram)) {
				ScheduleSaveToCache();
				NotifyBadgeChanges();
			}
		});
}

void MaybeFetchProfile(not_null<PeerData*> peer) {
	auto &state = State();
	if (!state.peerWatchers.contains(peer.get())) {
		const auto weak = base::make_weak(&peer->session());
		const auto id = peer->id;
		state.peerWatchers[peer.get()] = [weak, id] {
			if (const auto session = weak.get()) {
				if (const auto current = session->data().peerLoaded(id)) {
					session->changes().peerUpdated(
						current,
						Data::PeerUpdate::Flag::EmojiStatus);
				}
			}
		};
		peer->session().lifetime().add([key = peer.get()] {
			State().peerWatchers.erase(key);
		});
	}
	if (!peer->isUser()) {
		return;
	}
	const auto bare = BareId(peer);
	if (!bare) {
		return;
	}
	const auto existing = state.items.find(bare);
	if (existing != state.items.end()
		&& existing->second.status != u"NONE"_q
		&& existing->second.status != u"API_ERROR"_q) {
		return;
	}
	const auto now = QDateTime::currentSecsSinceEpoch();
	const auto retry = state.nextProfileAttempt.find(bare);
	if (state.requestedIds.contains(bare)
		|| (retry != state.nextProfileAttempt.end() && retry->second > now)) {
		return;
	}
	state.requestedIds.insert(bare);
	if (!state.manager) {
		state.manager = new QNetworkAccessManager(qApp);
	}
	Extera::WsProxy::ApplyHttpProxy(state.manager);
	const auto url = u"https://api.exteragram.app/api/v1/profiles/"_q + QString::number(bare);
	auto request = QNetworkRequest(QUrl(url));
	request.setRawHeader("User-Agent", "oxDesktop/" APP_VERSION);
	request.setRawHeader("Accept", "application/json");
	request.setTransferTimeout(8000);
	Extera::WsProxy::PrepareFrontedRequest(request);
	const auto reply = state.manager->get(request);
	const auto weakSession = base::make_weak(&peer->session());
	QObject::connect(reply, &QNetworkReply::finished, [reply, peer, weakSession, bare] {
		reply->deleteLater();
		auto &state = State();
		state.requestedIds.erase(bare);
		const auto httpCode = reply->attribute(
			QNetworkRequest::HttpStatusCodeAttribute).toInt();
		auto applied = false;
		if (reply->error() == QNetworkReply::NoError) {
			const auto bytes = reply->readAll();
			if (!bytes.isEmpty()
				&& ApplyProfiles(bytes, ProfileSource::ExteraGram)) {
				ScheduleSaveToCache();
				applied = true;
			}
		} else if (httpCode == 404) {
			if (!state.items.contains(bare) || state.items[bare].status == u"API_ERROR"_q) {
				Profile profile;
				profile.id = bare;
				profile.status = u"NONE"_q;
				state.items[bare] = std::move(profile);
			}
			state.nextProfileAttempt[bare] = QDateTime::currentSecsSinceEpoch() + 3600;
			applied = true;
		}
		if (!applied) {
			state.nextProfileAttempt[bare] = QDateTime::currentSecsSinceEpoch() + 60;
			if (!state.items.contains(bare)) {
				Profile profile;
				profile.id = bare;
				profile.status = u"API_ERROR"_q;
				profile.badgeText = u"Ошибка запроса API"_q;
				state.items[bare] = std::move(profile);
			}
		}
		if (const auto session = weakSession.get()) {
			crl::on_main(session, [peer, session] {
				session->changes().peerUpdated(
					peer,
					Data::PeerUpdate::Flag::EmojiStatus);
			});
		}
	});
}

} // namespace

void StartBadges() {
	static auto started = false;
	if (started) {
		return;
	}
	started = true;

	for (const auto &p : {
			CachePath(),
			LegacyProfilesPath(),
			LegacyBadgesPath() }) {
		auto f = QFile(p);
		if (f.open(QIODevice::ReadOnly)) {
			ApplyProfiles(f.readAll(), ProfileSource::Cache);
		}
	}

	for (const auto &p : {
			cWorkingDir() + u"badges.json"_q,
			u":/badges.json"_q }) {
		auto f = QFile(p);
		if (f.open(QIODevice::ReadOnly)) {
			ApplyProfiles(f.readAll(), ProfileSource::OxDesktop);
		}
	}

	for (const auto &p : {
			cWorkingDir() + u"trusted_hashes.json"_q,
			u":/trusted_hashes.json"_q,
			cWorkingDir() + u"tdata/trusted_hashes.json"_q }) {
		auto f = QFile(p);
		if (f.open(QIODevice::ReadOnly)) {
			ApplyTrustedHashes(f.readAll());
		}
	}

	const auto manager = new QNetworkAccessManager(qApp);
	RefreshProfiles(manager);

	const auto timer = new QTimer(manager);
	QObject::connect(timer, &QTimer::timeout, [=] {
		RefreshProfiles(manager);
	});
	timer->start(kRefreshInterval);
}

BadgeKind BadgeKindFor(not_null<PeerData*> peer) {
	const auto bare = BareId(peer);
	if (!bare) {
		return BadgeKind::None;
	}
	MaybeFetchProfile(peer);
	const auto &items = State().items;
	const auto it = items.find(bare);
	if (it == end(items)) {
		return BadgeKind::None;
	}
	const auto &profile = it->second;
	if (profile.status == u"OWNER"_q) {
		return BadgeKind::Owner;
	}
	if (profile.status == u"DEVELOPER"_q) {
		return BadgeKind::Developer;
	} else if (profile.status == u"OFFICIAL"_q) {
		return BadgeKind::Official;
	} else if (profile.status == u"SUPPORTER"_q) {
		// ExteraGram's API models regular supporters as a USER profile with
		// status=SUPPORTER and may omit an explicit badge document. Keep the
		// default supporter badge visible in that case.
		return BadgeKind::Extera;
	} else if (profile.status == u"DONOR"_q) {
		return BadgeKind::Donor;
	} else if (profile.status == u"BUGHELPER"_q) {
		return BadgeKind::Bughelper;
	} else if (profile.status == u"TRUSTED"_q) {
		return BadgeKind::Trusted;
	}
	if (profile.badgeDocumentId != 0) {
		return BadgeKind::Custom;
	}
	return BadgeKind::None;
}

bool BadgeApiError(not_null<PeerData*> peer) {
	const auto bare = BareId(peer);
	if (!bare) {
		return false;
	}
	const auto &items = State().items;
	const auto it = items.find(bare);
	return (it != end(items)) && (it->second.status == u"API_ERROR"_q);
}

bool IsOxDesktopBadge(not_null<PeerData*> peer) {
	const auto i = State().items.find(BareId(peer));
	if (i == State().items.end()) {
		return false;
	}
	// ExteraGram's API uses USER / CHAT; oxDesktop's registry uses role names.
	const auto type = i->second.type.toLower();
	return type == u"owner"_q || type == u"developer"_q
		|| type == u"official"_q || type == u"extera"_q 
		|| type == u"bughelper"_q || type == u"donor"_q
		|| type == u"trusted"_q || type == u"custom"_q;
}

DocumentId BadgeEmoji(not_null<PeerData*> peer) {
	const auto bare = BareId(peer);
	if (!bare) {
		return DocumentId();
	}
	MaybeFetchProfile(peer);
	const auto &items = State().items;
	const auto it = items.find(bare);
	if (it != end(items)) {
		const auto &profile = it->second;
		if (profile.badgeDocumentId != 0) {
			return profile.badgeDocumentId;
		}
		if (profile.status == u"OWNER"_q) {
			return profile.badgeDocumentId ? profile.badgeDocumentId : kCustomEmoji;
		} else if (profile.status == u"DEVELOPER"_q) {
			return kDeveloperEmoji;	
		} else if (profile.status == u"OFFICIAL"_q) {
			return kOfficialEmoji;
		} else if (profile.status == u"SUPPORTER"_q) {
			return kExteraEmoji;
		} else if (profile.type == u"extera"_q) {
			return kExteraEmoji;
		} else if (profile.status == u"BUGHELPER"_q) {
			return kBughelperEmoji;
		} else if (profile.status == u"DONOR"_q) {
			return kDonorEmoji;
		} else if (profile.status == u"TRUSTED"_q) {
			return kTrustedEmoji;
		}
	}
	return DocumentId();
}

bool BadgeHasCustomEmoji(not_null<PeerData*> peer) {
	const auto bare = BareId(peer);
	if (!bare) {
		return false;
	}
	MaybeFetchProfile(peer);
	const auto &items = State().items;
	const auto it = items.find(bare);
	return (it != end(items)) && (it->second.badgeDocumentId != 0);
}

QString BadgeCustomText(not_null<PeerData*> peer) {
	const auto bare = BareId(peer);
	if (!bare) {
		return QString();
	}
	MaybeFetchProfile(peer);
	const auto &items = State().items;
	const auto it = items.find(bare);
	if (it != end(items)) {
		const auto &profile = it->second;
		if (!profile.badgeText.isEmpty()) {
			auto text = profile.badgeText;
			return text.replace(u"**"_q, QString());
		}
	}
	return QString();
}

int BadgeNumber(not_null<PeerData*> peer) {
	const auto bare = BareId(peer);
	if (!bare) {
		return 0;
	}
	MaybeFetchProfile(peer);
	const auto &items = State().items;
	const auto it = items.find(bare);
	if (it != end(items)) {
		return it->second.number;
	}
	return 0;
}

DocumentId BadgeTypeEmoji(const QString &type) {
	if (type == u"owner"_q) {
		return kCustomEmoji;
	} else if (type == u"developer"_q) {
		return kDeveloperEmoji;
	} else if (type == u"official"_q) {
		return kOfficialEmoji;
	} else if (type == u"extera"_q) {
		return kExteraEmoji;
	} else if (type == u"bughelper"_q) {
		return kBughelperEmoji;
	} else if (type == u"donor"_q) {
		return kDonorEmoji;
	} else if (type == u"trusted"_q) {
		return kTrustedEmoji;
	} else if (type == u"custom"_q) {
		return kCustomEmoji;
	}
	return DocumentId();
}

std::optional<std::vector<TrustedSource>> TrustedSources() {
	const auto &state = State();
	if (state.trustedSources.empty()) {
		return state.trustedSources;
	}
	return state.trustedSources;
}

bool IsTrustedHash(const QString &sha256) {
	if (sha256.isEmpty()) {
		return false;
	}
	const auto &state = State();
	return state.trustedHashes.contains(sha256.toLower());
}

void RequestNowPlaying(
		not_null<PeerData*> peer,
		Fn<void(NowPlayingInfo)> done) {
	if (!done) {
		return;
	}
	const auto bare = peer->isUser() ? BareId(peer) : 0ULL;
	if (!bare) {
		done({});
		return;
	}
	auto &state = State();
	if (!state.manager) {
		state.manager = new QNetworkAccessManager(qApp);
	}
	Extera::WsProxy::ApplyHttpProxy(state.manager);
	auto request = QNetworkRequest(QUrl(
		u"https://api.exteragram.app/api/v1/profiles/"_q
		+ QString::number(bare)
		+ u"/now-playing"_q));
	request.setRawHeader("User-Agent", "oxDesktop/" APP_VERSION);
	request.setRawHeader("Accept", "application/json");
	request.setTransferTimeout(6000);
	Extera::WsProxy::PrepareFrontedRequest(request);
	const auto reply = state.manager->get(request);
	QObject::connect(reply, &QNetworkReply::finished, [reply, done = std::move(done)] {
		reply->deleteLater();
		if (reply->error() != QNetworkReply::NoError) {
			done({});
			return;
		}
		const auto doc = QJsonDocument::fromJson(reply->readAll());
		const auto obj = doc.object();
		const auto playing = obj.value(u"is_playing"_q).toBool(
			obj.value(u"playing"_q).toBool(true));
		const auto track = obj.contains(u"track"_q)
			? obj.value(u"track"_q).toObject()
			: obj;
		const auto title = track.value(u"name"_q).toString(
			track.value(u"title"_q).toString());
		auto artist = track.value(u"artist"_q).toString();
		if (artist.isEmpty() && track.value(u"artists"_q).isArray()) {
			QStringList list;
			for (const auto &v : track.value(u"artists"_q).toArray()) {
				const auto name = v.isObject()
					? v.toObject().value(u"name"_q).toString()
					: v.toString();
				if (!name.isEmpty()) {
					list.push_back(name);
				}
			}
			artist = list.join(u", "_q);
		}
		if (!playing || title.isEmpty()) {
			done({});
			return;
		}
		done(NowPlayingInfo{
			.playing = true,
			.title = title,
			.artist = artist,
		});
	});
}

} // namespace Extera
