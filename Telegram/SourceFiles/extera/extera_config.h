#pragma once

#include "base/timer.h"

#include <QtCore/QHash>
#include <QtCore/QJsonObject>
#include <QtCore/QJsonValue>

namespace Extera {

class Config final {
public:
	[[nodiscard]] static Config &Instance();

	void setWorkingDir(const QString &path);

	[[nodiscard]] bool boolValue(const QString &key) const;
	[[nodiscard]] int intValue(const QString &key) const;
	[[nodiscard]] QString stringValue(const QString &key) const;

	void setBool(const QString &key, bool value);
	void setInt(const QString &key, int value);
	void setString(const QString &key, const QString &value);
	void set(const QString &key, QJsonValue value);
	[[nodiscard]] bool hasKey(const QString &key) const;

	[[nodiscard]] rpl::producer<bool> boolChanges(const QString &key) const;
	[[nodiscard]] rpl::producer<int> intChanges(const QString &key) const;
	[[nodiscard]] rpl::producer<QString> stringChanges(
		const QString &key) const;
	[[nodiscard]] rpl::producer<QString> changes() const;

	static constexpr auto kMaxBackupBytes = 1024 * 1024;
	[[nodiscard]] bool exportToFile(const QString &destination) const;
	[[nodiscard]] static bool CanImportJson(const QByteArray &data);
	bool importJson(const QByteArray &data);
	void reset();
	bool saveNow();

private:
	Config();

	[[nodiscard]] QJsonValue value(const QString &key) const;
	void load();
	[[nodiscard]] QString path() const;

	QString _path;
	QJsonObject _values;
	// Hash index of _values. Qt 6 QJsonObject finds keys by a linear scan,
	// and settings are read on every paint of every message.
	QHash<QString, QJsonValue> _index;
	rpl::event_stream<QString> _changes;
	base::Timer _saveTimer;
	bool _loaded = false;

};

[[nodiscard]] bool Bool(const QString &key, bool fallback = false);
[[nodiscard]] bool IsBoolKey(const QString &key);
[[nodiscard]] bool HasKey(const QString &key);
void Set(const QString &key, QJsonValue value);
[[nodiscard]] int Int(const QString &key);
[[nodiscard]] QString String(const QString &key);
[[nodiscard]] int RecentStickersLimit(int serverLimit);

} // namespace Extera
