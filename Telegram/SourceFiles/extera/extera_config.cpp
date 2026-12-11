#include "extera/extera_config.h"

#include <QtCore/QCoreApplication>
#include <QtCore/QJsonDocument>
#include <QtCore/QFile>
#include <QtCore/QSaveFile>
#include <QtCore/QFileInfo>
#include <QtCore/QDir>

#include "logs.h"

#include <optional>

namespace Extera {
namespace {

constexpr auto kSaveDelay = crl::time(1000);

[[nodiscard]] const QJsonObject &Defaults() {
	static const auto result = QJsonObject{
		{ u"translate_button"_q, true },
		{ u"translate_chats"_q, false },
		{ u"translate_provider"_q, 0 },
		{ u"ocr_enabled"_q, true },
		{ u"ocr_show_button"_q, true },
		{ u"translate_target"_q, QString() },
		{ u"translate_follow_app"_q, false },
		{ u"translate_skip"_q, QString() },
		{ u"disable_number_rounding"_q, false },
		{ u"time_with_seconds"_q, true },
		{ u"filter_zalgo"_q, true },
		{ u"download_boost"_q, 0 },
		{ u"upload_boost"_q, false },
		{ u"relative_last_seen"_q, false },
		{ u"lastseen_local"_q, true },
		{ u"hide_phone"_q, true },
		{ u"monet_colors"_q, false },
		{ u"show_id_dc"_q, 1 },
		{ u"hide_archive"_q, false },

		{ u"avatar_corners"_q, 28 },
		{ u"single_corner_radius"_q, true },
		{ u"hide_status"_q, false },
		{ u"hide_stories"_q, false },
		{ u"sender_mini_avatars"_q, false },
		{ u"folder_title_style"_q, 0 },
		{ u"folder_counter"_q, 0 },
		{ u"folder_unmuted_only"_q, false },
		{ u"hide_all_chats"_q, false },
		{ u"streamer_mode"_q, false },
		{ u"streamer_full"_q, false },
		{ u"streamer_capture"_q, 0 },
		{ u"menu_order"_q, QString() },
		{ u"menu_hidden"_q, QString() },
		{ u"streamer_name"_q, true },
		{ u"streamer_avatar"_q, true },
		{ u"streamer_profile"_q, true },
		{ u"streamer_private"_q, true },
		{ u"streamer_channels"_q, true },
		{ u"streamer_phone"_q, 0 },
		{ u"streamer_username"_q, 0 },
		{ u"streamer_id"_q, 0 },
		{ u"streamer_private_avatar"_q, true },
		{ u"streamer_private_name"_q, true },
		{ u"streamer_private_text"_q, true },
		{ u"streamer_bots_avatar"_q, true },
		{ u"streamer_bots_name"_q, true },
		{ u"streamer_bots_text"_q, true },
		{ u"streamer_groups_avatar"_q, true },
		{ u"streamer_groups_name"_q, true },
		{ u"streamer_groups_text"_q, true },
		{ u"streamer_channels_avatar"_q, false },
		{ u"streamer_channels_name"_q, false },
		{ u"streamer_channels_text"_q, true },
		{ u"streamer_shown"_q, QString() },
		{ u"streamer_hidden"_q, QString() },
		{ u"feed_in_menu"_q, true },
		{ u"feed_wide_posts"_q, true },
		{ u"wide_posts_group"_q, true },
		{ u"ox_md3_chats"_q, true },
		{ u"ox_md3_glow"_q, true },
		{ u"feed_unread_counter"_q, true },
		{ u"feed_include_archived"_q, true },
		{ u"feed_hidden"_q, QString() },
		{ u"feed_categories"_q, QString() },
		{ u"feed_category"_q, 0 },
		{ u"system_emoji"_q, false },

		{ u"sticker_size"_q, 14 },
		{ u"sticker_time"_q, 0 },
		{ u"unlimited_recent_stickers"_q, true },
		{ u"hide_reactions_private"_q, false },
		{ u"hide_reactions_groups"_q, false },
		{ u"hide_reactions_channels"_q, false },
		{ u"double_click_incoming"_q, 0 },
		{ u"double_click_outgoing"_q, 0 },
		{ u"disable_notification_delay"_q, false },
		{ u"disable_telegram_ai"_q, false },
		{ u"telegram_ai_editor"_q, true },
		{ u"telegram_ai_summaries"_q, true },
		{ u"disable_greeting_sticker"_q, false },
		{ u"disable_markdown"_q, false },
		{ u"comma_after_mention"_q, false },
		{ u"hide_copy_toast"_q, false },
		{ u"chars_counter"_q, true },
		{ u"select_service"_q, true },
		{ u"gif_bot"_q, QString() },
		{ u"favorite_emoji"_q, QString() },
		{ u"auto_update"_q, 1 },
		{ u"plugins_no_auto_safe"_q, false },
		{ u"quote_reply"_q, false },
		{ u"quote_deleted_text"_q, true },
		{ u"quote_deleted_author"_q, true },
		{ u"name_accent"_q, false },
		{ u"inline_math"_q, true },
		{ u"hide_send_as"_q, false },
		{ u"remove_message_tail"_q, false },
		{ u"edited_icon"_q, true },
		{ u"online_indicator"_q, true },
		{ u"forward_count"_q, true },
		{ u"hide_share_button"_q, false },
		{ u"menu_copy_photo"_q, true },
		{ u"menu_save"_q, true },
		{ u"menu_repeat"_q, false },
		{ u"menu_quick_row"_q, true },
		{ u"menu_quick_items"_q, u"reply,delete,copy,forward,pin"_q },
		{ u"menu_history"_q, true },
		{ u"menu_details"_q, true },
		{ u"menu_clean_link"_q, true },
		{ u"show_report_button"_q, false },
		{ u"always_send_hd"_q, true },
		{ u"video_seek_step"_q, 5 },
		{ u"prefer_original_quality"_q, true },
		{ u"pause_on_minimize_video"_q, false },
		{ u"pause_on_minimize_voice"_q, false },
		{ u"pause_on_minimize_round"_q, false },

		{ u"md3_switches"_q, true },
		{ u"md3_sliders"_q, true },
		{ u"ox_md3_chats"_q, true },
		{ u"ox_md3_glow"_q, true },
		{ u"material_design"_q, true },
		{ u"custom_chat_themes"_q, true },
		{ u"app_icon"_q, QString() },
		{ u"app_icon_square"_q, false },
		{ u"full_members"_q, true },
		{ u"ws_proxy"_q, false },
		{ u"ws_proxy_auto"_q, true },
		{ u"ws_proxy_auto_timeout_ms"_q, 7500 },
		{ u"ws_proxy_secret"_q, QString() },
		{ u"ws_proxy_port"_q, 0 },
		{ u"welcome_shown"_q, false },
		{ u"wizard_shown"_q, false },
		{ u"changelog_seen"_q, 0 },
		{ u"notify_sound"_q, QString() },
		{ u"local_premium_emoji"_q, true },
		{ u"poll_results_before_voting"_q, true },
		{ u"bottom_button"_q, 0 },
		{ u"wide_posts"_q, false },
		{ u"ai_chat_provider"_q, 0 },
		{ u"ai_chat_custom_url"_q, QString() },
		{ u"ai_chat_custom_model"_q, QString() },
		{ u"sponsor_subscribed"_q, false },
		{ u"ai_chat_key"_q, QString() },
		{ u"ai_chat_model"_q, 0 },
		{ u"ai_chat_role"_q, 0 },
		{ u"ai_chat_history"_q, 3 },
		{ u"ai_chat_streaming"_q, true },
		{ u"ai_chat_temperature"_q, 10 },
		{ u"plugins_enabled"_q, true },
		{ u"plugins_pinned"_q, QString() },
		{ u"plugins_sort_mode"_q, 0 },
		{ u"plugins_developer_mode"_q, false },
		{ u"plugins_compact_view"_q, false },
		{ u"plugins_unknown_sources"_q, false },
		// New opt-in key prevents the previous default-on preference from
		// enabling an unverified worker after upgrade.
		{ u"plugins_auto_isolation_v2"_q, false },
		{ u"plugins_safe_mode"_q, false },

		{ u"queue_reply"_q, true },
		{ u"static_reactions_enabled"_q, false },
		{ u"static_reactions_list"_q, u"❤️,👍,🔥,🎉,👏,⚡,🥰,😂,🤩,🙏"_q },
		{ u"smart_bug_report_helper"_q, true },
		{ u"mini_player_always_on_top"_q, false },
		{ u"window_always_on_top"_q, false },
		{ u"mini_player_compact"_q, false },
		{ u"media_deduplication"_q, true },
		{ u"polls_in_pm"_q, true },
		{ u"default_forward_mode"_q, 0 },
		{ u"gapless_playback"_q, true },
		{ u"lyrics_quote_card"_q, true },
		{ u"shadow_drafts_enabled"_q, true },
		{ u"hud_quick_switcher"_q, true },
		{ u"audio_looper_enabled"_q, true },
		{ u"pitch_preserved_speed"_q, true },
		{ u"ghost_mode"_q, true },
		{ u"ghost_hide_online"_q, true },
		{ u"ghost_hide_read_channels"_q, true },
		{ u"ghost_hide_read_groups"_q, true },
		{ u"ghost_hide_read_pms"_q, true },
		{ u"ghost_hide_typing"_q, true },
		{ u"anti_delete"_q, true },
		{ u"deleted_mark_text"_q, u"Удалено"_q },
		{ u"deleted_mark_color"_q, u"#e53935"_q },
		{ u"deleted_opacity"_q, 30 },
		{ u"local_audio_player"_q, true },
		{ u"custom_font_enabled"_q, false },
		{ u"custom_font_family"_q, QString() },
		{ u"custom_font_path"_q, QString() },
		{ u"amoled_pure_black"_q, false },
	};
	return result;
}

[[nodiscard]] const QHash<QString, QJsonValue> &DefaultsIndex() {
	static const auto result = [] {
		const auto &defaults = Defaults();
		auto index = QHash<QString, QJsonValue>();
		index.reserve(defaults.size());
		for (auto i = defaults.constBegin(); i != defaults.constEnd(); ++i) {
			index.insert(i.key(), i.value());
		}
		return index;
	}();
	return result;
}

// Only explicitly portable preferences belong in a file users may share.
struct PortableOption {
	QString key;
	int min = 0;
	int max = 0;
	int step = 1;

	[[nodiscard]] bool accepts(const QJsonValue &value) const {
		if (key == u"video_seek_step"_q) {
			const auto seconds = value.toInt();
			return seconds == 5 || seconds == 10 || seconds == 15 || seconds == 30;
		}
		if (!max) {
			return value.isBool();
		}
		const auto number = value.toInt(-1);
		return number >= min && number <= max && (number - min) % step == 0;
	}
};

const PortableOption kPortableOptions[] = {
	{ u"disable_number_rounding"_q },
	{ u"time_with_seconds"_q },
	{ u"filter_zalgo"_q },
	{ u"relative_last_seen"_q },
	{ u"lastseen_local"_q },
	{ u"monet_colors"_q },
	{ u"hide_archive"_q },
	{ u"avatar_corners"_q, 0, 28 },
	{ u"single_corner_radius"_q },
	{ u"hide_status"_q },
	{ u"hide_stories"_q },
	{ u"sender_mini_avatars"_q },
	{ u"folder_title_style"_q, 0, 2 },
	{ u"folder_counter"_q, 0, 1 },
	{ u"folder_unmuted_only"_q },
	{ u"hide_all_chats"_q },
	{ u"feed_in_menu"_q },
	{ u"feed_wide_posts"_q },
	{ u"wide_posts_group"_q },
	{ u"feed_unread_counter"_q },
	{ u"ox_md3_chats"_q },
	{ u"ox_md3_glow"_q },
	{ u"sticker_size"_q, 4, 20 },
	{ u"sticker_time"_q, 0, 2 },
	{ u"unlimited_recent_stickers"_q },
	{ u"hide_reactions_private"_q },
	{ u"hide_reactions_groups"_q },
	{ u"hide_reactions_channels"_q },
	{ u"double_click_incoming"_q, 0, 5 },
	{ u"double_click_outgoing"_q, 0, 5 },
	{ u"disable_greeting_sticker"_q },
	{ u"disable_markdown"_q },
	{ u"comma_after_mention"_q },
	{ u"hide_copy_toast"_q },
	{ u"chars_counter"_q },
	{ u"select_service"_q },
	{ u"name_accent"_q },
	{ u"inline_math"_q },
	{ u"remove_message_tail"_q },
	{ u"edited_icon"_q },
	{ u"online_indicator"_q },
	{ u"forward_count"_q },
	{ u"hide_share_button"_q },
	{ u"menu_copy_photo"_q },
	{ u"menu_save"_q },
	{ u"menu_repeat"_q },
	{ u"menu_quick_row"_q },
	{ u"menu_history"_q },
	{ u"menu_details"_q },
	{ u"menu_clean_link"_q },
	{ u"show_report_button"_q },
	{ u"video_seek_step"_q },
	{ u"pause_on_minimize_video"_q },
	{ u"pause_on_minimize_voice"_q },
	{ u"pause_on_minimize_round"_q },
	{ u"md3_switches"_q },
	{ u"md3_sliders"_q },
	{ u"material_design"_q },
	{ u"custom_chat_themes"_q },
	{ u"bottom_button"_q, 0, 2 },
	{ u"wide_posts"_q },
	{ u"mini_player_always_on_top"_q },
	{ u"mini_player_compact"_q },
	{ u"gapless_playback"_q },
	{ u"lyrics_quote_card"_q },
	{ u"hud_quick_switcher"_q },
	{ u"audio_looper_enabled"_q },
	{ u"pitch_preserved_speed"_q },
	{ u"deleted_opacity"_q, 0, 80, 10 },
	{ u"amoled_pure_black"_q },
};

[[nodiscard]] QJsonObject ReadBackup(const QByteArray &data) {
	if (data.size() > Config::kMaxBackupBytes) {
		return {};
	}
	const auto root = QJsonDocument::fromJson(data).object();
	auto values = root;
	if (root.contains(u"format"_q)) {
		if (root.value(u"format"_q).toString() != u"oxDesktop-settings"_q
			|| root.value(u"version"_q).toInt() != 1) {
			return {};
		}
		values = root.value(u"settings"_q).toObject();
	}
	auto result = QJsonObject();
	for (const auto &option : kPortableOptions) {
		const auto value = values.value(option.key);
		if (!value.isUndefined()) {
			if (!option.accepts(value)) {
				return {};
			}
			result.insert(option.key, value);
		}
	}
	return result;
}

} // namespace

Config &Config::Instance() {
	static const auto result = new Config();
	return *result;
}

Config::Config()
: _saveTimer([=] { saveNow(); }) {
}

void Config::setWorkingDir(const QString &path) {
	_path = QDir(path).filePath(u"tdata/extera.json"_q);
	_loaded = false;
	_values = QJsonObject();
	_index.clear();
	load();
}

QString Config::path() const {
	return _path;
}

void Config::load() {
	if (_loaded) {
		return;
	}
	if (_path.isEmpty()) {
		return;
	}
	_loaded = true;
	_values = Defaults();
	// A missing or damaged extera.json (killed mid-write by an older build,
	// disk errors) used to reset every setting; take the newest readable
	// backup instead.
	const auto read = [](const QString &path) -> std::optional<QJsonObject> {
		auto file = QFile(path);
		if (!file.open(QIODevice::ReadOnly)) {
			return std::nullopt;
		}
		const auto document = QJsonDocument::fromJson(file.readAll());
		if (!document.isObject() || document.object().isEmpty()) {
			return std::nullopt;
		}
		return document.object();
	};
	auto loaded = read(path());
	if (!loaded) {
		const auto dir = QFileInfo(path()).dir().absolutePath();
		for (const auto index : { 1, 2, 3 }) {
			const auto backup = dir
				+ u"/extera_config.backup.%1.json"_q.arg(index);
			if ((loaded = read(backup))) {
				LOG(("Extera Config: restored settings from %1.").arg(backup));
				_saveTimer.callOnce(kSaveDelay);
				break;
			}
		}
	}
	const auto existing = loaded.has_value();
	if (loaded) {
		for (auto i = loaded->constBegin(); i != loaded->constEnd(); ++i) {
			_values.insert(i.key(), i.value());
		}
	}
#if defined Q_OS_WIN || defined Q_OS_LINUX
#ifdef Q_OS_WIN
	const auto installDir = QCoreApplication::applicationDirPath();
#else
	const auto image = qEnvironmentVariable("APPIMAGE");
	const auto installDir = QDir::isAbsolutePath(image)
		? QFileInfo(image).absolutePath()
		: QString();
#endif
	auto components = QFile(QDir(installDir).filePath(u"ox-components.ini"_q));
	if (!installDir.isEmpty() && components.open(QIODevice::ReadOnly)) {
		const auto choices = components.read(8).trimmed();
		const auto marker = u"installer_components"_q;
		const auto previous = _values.value(marker).toString().toLatin1();
		if (choices.size() == 3 && choices != previous
			&& choices.count('0') + choices.count('1') == 3) {
			const auto apply = [&](int index, const QString &key) {
				const auto enabled = choices[index] == '1';
				if (!existing || (previous.size() == 3
						? previous[index] != choices[index]
						: !enabled)) {
					_values.insert(key, enabled);
				}
			};
			apply(0, u"ocr_enabled"_q);
			apply(1, u"plugins_enabled"_q);
			apply(2, u"ws_proxy_auto"_q);
			_values.insert(marker, QString::fromLatin1(choices));
			saveNow();
		}
	}
#endif
	_index.clear();
	_index.reserve(_values.size());
	for (auto i = _values.constBegin(); i != _values.constEnd(); ++i) {
		_index.insert(i.key(), i.value());
	}
}

bool Config::hasKey(const QString &key) const {
	return DefaultsIndex().contains(key);
}

QJsonValue Config::value(const QString &key) const {
	if (!_loaded) {
		const_cast<Config*>(this)->load();
	}
	if (_loaded) {
		const auto i = _index.constFind(key);
		if (i != _index.constEnd()) {
			return *i;
		}
	}
	return DefaultsIndex().value(key);
}

void Config::set(const QString &key, QJsonValue value) {
	load();
	if (const auto i = _index.constFind(key)
		; i != _index.constEnd() && *i == value) {
		return;
	}
	_values.insert(key, value);
	_index.insert(key, value);
	if (key.startsWith(u"plugins_"_q)) {
		saveNow();
	} else {
		_saveTimer.callOnce(kSaveDelay);
	}
	_changes.fire_copy(key);
}

bool Config::boolValue(const QString &key) const {
	return value(key).toBool();
}

int Config::intValue(const QString &key) const {
	return value(key).toInt();
}

QString Config::stringValue(const QString &key) const {
	return value(key).toString();
}

void Config::setBool(const QString &key, bool value) {
	set(key, value);
}

void Config::setInt(const QString &key, int value) {
	set(key, value);
}

void Config::setString(const QString &key, const QString &value) {
	set(key, value);
}

rpl::producer<bool> Config::boolChanges(const QString &key) const {
	return rpl::single(
		boolValue(key)
	) | rpl::then(_changes.events(
	) | rpl::filter(
		rpl::mappers::_1 == key
	) | rpl::map([=] {
		return boolValue(key);
	})) | rpl::distinct_until_changed();
}

rpl::producer<QString> Config::stringChanges(const QString &key) const {
	return rpl::single(
		stringValue(key)
	) | rpl::then(_changes.events(
	) | rpl::filter(
		rpl::mappers::_1 == key
	) | rpl::map([=] {
		return stringValue(key);
	})) | rpl::distinct_until_changed();
}

rpl::producer<int> Config::intChanges(const QString &key) const {
	return rpl::single(
		intValue(key)
	) | rpl::then(_changes.events(
	) | rpl::filter(
		rpl::mappers::_1 == key
	) | rpl::map([=] {
		return intValue(key);
	})) | rpl::distinct_until_changed();
}

rpl::producer<QString> Config::changes() const {
	return _changes.events();
}

bool Config::exportToFile(const QString &destination) const {
	const auto target = QFileInfo(destination);
	const auto config = QFileInfo(path());
	if (destination.isEmpty()
		|| target.absoluteFilePath() == config.absoluteFilePath()
		|| (config.exists() && target == config)) {
		return false;
	}
	auto settings = QJsonObject();
	for (const auto &option : kPortableOptions) {
		const auto current = value(option.key);
		if (option.accepts(current)) {
			settings.insert(option.key, current);
		}
	}
	const auto data = QJsonDocument(QJsonObject{
		{ u"format"_q, u"oxDesktop-settings"_q },
		{ u"version"_q, 1 },
		{ u"settings"_q, settings },
	}).toJson(QJsonDocument::Indented);
	auto file = QSaveFile(destination);
	return file.open(QIODevice::WriteOnly)
		&& file.write(data) == data.size()
		&& file.commit();
}

bool Config::CanImportJson(const QByteArray &data) {
	return !ReadBackup(data).isEmpty();
}

bool Config::importJson(const QByteArray &data) {
	const auto imported = ReadBackup(data);
	if (imported.isEmpty()) {
		return false;
	}
	load();
	const auto previous = _values;
	auto changed = QStringList();
	for (auto i = imported.constBegin(); i != imported.constEnd(); ++i) {
		if (value(i.key()) != i.value()) {
			_values.insert(i.key(), i.value());
			changed.push_back(i.key());
		}
	}
	if (changed.isEmpty()) {
		return true;
	}
	if (!saveNow()) {
		_values = previous;
		_saveTimer.callOnce(kSaveDelay);
		return false;
	}
	for (const auto &key : changed) {
		_index.insert(key, _values.value(key));
	}
	for (const auto &key : changed) {
		_changes.fire_copy(key);
	}
	return true;
}

void Config::reset() {
	load();
	const auto keys = _values.keys();
	for (const auto &key : keys) {
		if (key == u"installer_components"_q) {
			continue;
		}
		set(key, Defaults().value(key));
	}
}

bool Config::saveNow() {
	_saveTimer.cancel();
	if (_path.isEmpty()) {
		return false;
	}
	// Rolling config backup rotation (keep up to 3 versions)
	if (!QDir().mkpath(QFileInfo(path()).absolutePath())) {
		return false;
	}
	const auto p = path();
	const auto readable = [&] {
		auto file = QFile(p);
		return file.open(QIODevice::ReadOnly)
			&& QJsonDocument::fromJson(file.readAll()).isObject();
	};
	if (QFile::exists(p) && readable()) {
		const auto dir = QFileInfo(p).dir().absolutePath();
		const auto b1 = dir + u"/extera_config.backup.1.json"_q;
		const auto b2 = dir + u"/extera_config.backup.2.json"_q;
		const auto b3 = dir + u"/extera_config.backup.3.json"_q;
		if (QFile::exists(b2)) {
			QFile::remove(b3);
			QFile::rename(b2, b3);
		}
		if (QFile::exists(b1)) {
			QFile::rename(b1, b2);
		}
		QFile::copy(p, b1);
	}
	auto file = QSaveFile(path());
	if (!file.open(QIODevice::WriteOnly)) {
		return false;
	}
	const auto bytes = QJsonDocument(_values).toJson(QJsonDocument::Indented);
	if (file.write(bytes) != bytes.size()) {
		return false;
	}
	return file.commit();
}

bool IsBoolKey(const QString &key) {
	return DefaultsIndex().value(key).isBool();
}

bool HasKey(const QString &key) {
	return DefaultsIndex().contains(key);
}

void Set(const QString &key, QJsonValue value) {
	Config::Instance().set(key, std::move(value));
}

bool Bool(const QString &key, bool fallback) {
	if (!DefaultsIndex().contains(key)) {
		return fallback;
	}
	return Config::Instance().boolValue(key);
}

int Int(const QString &key) {
	return Config::Instance().intValue(key);
}

QString String(const QString &key) {
	return Config::Instance().stringValue(key);
}

int RecentStickersLimit(int serverLimit) {
	return Bool(u"unlimited_recent_stickers"_q)
		? std::max(serverLimit, 200)
		: serverLimit;
}

} // namespace Extera
