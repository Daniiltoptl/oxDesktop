#include "extera/extera_lastseen.h"

#include "extera/extera_config.h"

#include "base/timer.h"

#include <QtCore/QDir>
#include <QtCore/QFile>
#include <QtCore/QFileInfo>
#include <QtCore/QHash>
#include <QtCore/QMap>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QSaveFile>

#include <algorithm>
#include <utility>
#include <vector>

namespace Extera::Lastseen {
namespace {

constexpr auto kSaveDelay = crl::time(3000);
constexpr auto kMaxEntries = 5000;

class Store final {
public:
	explicit Store(const QString &accountPath);

	void observe(quint64 peerId, int timestamp);
	[[nodiscard]] int observed(quint64 peerId) const;
	void saveNow();

private:
	void load();
	void scheduleSave();

	QString _path;
	QMap<quint64, int> _values;
	base::Timer _saveTimer;
	bool _loaded = false;

};

Store::Store(const QString &accountPath)
: _path(QDir(accountPath).filePath(u"extera_lastseen.json"_q))
, _saveTimer([=] { saveNow(); }) {
}

void Store::load() {
	if (_loaded || _path.isEmpty()) {
		return;
	}
	_loaded = true;
	auto file = QFile(_path);
	if (!file.open(QIODevice::ReadOnly)) {
		return;
	}
	const auto document = QJsonDocument::fromJson(file.readAll());
	if (!document.isObject()) {
		return;
	}
	const auto object = document.object();
	for (auto i = object.constBegin(); i != object.constEnd(); ++i) {
		auto ok = false;
		const auto peerId = i.key().toULongLong(&ok);
		const auto timestamp = i.value().toInt();
		if (ok && timestamp > 0) {
			_values.insert(peerId, timestamp);
		}
	}
}

void Store::scheduleSave() {
	_saveTimer.callOnce(kSaveDelay);
}

void Store::observe(quint64 peerId, int timestamp) {
	if (!peerId || timestamp <= 0) {
		return;
	}
	load();
	const auto i = _values.find(peerId);
	if (i != _values.end() && i.value() >= timestamp) {
		return;
	}
	_values.insert(peerId, timestamp);
	if (_values.size() > kMaxEntries) {
		auto items = std::vector<std::pair<quint64, int>>();
		items.reserve(_values.size());
		for (auto i = _values.constBegin(); i != _values.constEnd(); ++i) {
			items.emplace_back(i.key(), i.value());
		}
		std::sort(items.begin(), items.end(), [](const auto &a, const auto &b) {
			return a.second > b.second;
		});
		_values.clear();
		for (auto i = 0; i != int(kMaxEntries); ++i) {
			_values.insert(items[i].first, items[i].second);
		}
	}
	scheduleSave();
}

int Store::observed(quint64 peerId) const {
	if (!_loaded) {
		const_cast<Store*>(this)->load();
	}
	const auto i = _values.constFind(peerId);
	return (i != _values.constEnd()) ? i.value() : 0;
}

void Store::saveNow() {
	if (!_loaded || _path.isEmpty()) {
		return;
	}
	auto object = QJsonObject();
	for (auto i = _values.constBegin(); i != _values.constEnd(); ++i) {
		object.insert(QString::number(i.key()), i.value());
	}
	const auto bytes = QJsonDocument(object).toJson(QJsonDocument::Compact);
	QDir().mkpath(QFileInfo(_path).absolutePath());
	auto file = QSaveFile(_path);
	if (!file.open(QIODevice::WriteOnly)) {
		return;
	}
	if (file.write(bytes) != bytes.size()) {
		return;
	}
	file.commit();
}

QHash<QString, Store*> &Stores() {
	static auto result = QHash<QString, Store*>();
	return result;
}

Store *Find(const QString &accountPath) {
	if (accountPath.isEmpty()) {
		return nullptr;
	}
	auto &stores = Stores();
	const auto i = stores.find(accountPath);
	if (i != stores.end()) {
		return i.value();
	}
	const auto store = new Store(accountPath);
	stores.insert(accountPath, store);
	return store;
}

} // namespace

bool Enabled() {
	return Extera::Bool(u"lastseen_local"_q, true);
}

void SetEnabled(bool value) {
	Extera::Config::Instance().setBool(u"lastseen_local"_q, value);
}

void Observe(
		const QString &accountPath,
		quint64 peerId,
		int timestamp) {
	if (const auto store = Find(accountPath)) {
		store->observe(peerId, timestamp);
	}
}

int Observed(const QString &accountPath, quint64 peerId) {
	if (const auto store = Find(accountPath)) {
		return store->observed(peerId);
	}
	return 0;
}

void Save(const QString &accountPath) {
	if (const auto store = Find(accountPath)) {
		store->saveNow();
	}
}

} // namespace Extera::Lastseen
