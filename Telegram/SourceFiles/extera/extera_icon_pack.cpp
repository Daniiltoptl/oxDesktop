#include "extera/extera_icon_pack.h"

#include "base/algorithm.h"
#include "core/application.h"

#include <QtCore/QDir>
#include <QtCore/QFile>
#include <QtCore/QFileInfo>
#include <QtCore/QHash>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>
#include <QtCore/QMap>
#include <QtCore/QMutex>
#include <QtCore/QMutexLocker>
#include <QtCore/QRegularExpression>
#include <QtCore/QSaveFile>
#include <QtCore/QSet>
#include <QtCore/QSettings>
#include <QtCore/QStandardPaths>
#include <QtCore/QUuid>
#include <QtCore/QVector>
#include <QtGui/QImageReader>
#include <QtGui/QPainter>
#include <QtSvg/QSvgRenderer>
#include <QtCore/QtMath>

#include <minizip/ioapi.h>
#include <minizip/unzip.h>

#include <algorithm>
#include <array>
#include <limits>
#include <memory>
#include <utility>

namespace Extera::IconPacks {
namespace {

constexpr auto kMetadataName = "metadata.json";
constexpr auto kMaxArchiveBytes = 64LL * 1024 * 1024;
constexpr auto kMaxMetadataBytes = 256LL * 1024;
constexpr auto kMaxEntries = 3000U;
constexpr auto kMaxTotalUnpacked = 100ULL * 1024 * 1024;
constexpr auto kMaxEntryUnpacked = 10ULL * 1024 * 1024;
constexpr auto kMaxCompressionRatio = 250ULL;
constexpr auto kMaxImagePixels = 16LL * 1024 * 1024;
constexpr auto kMaxRenderedSide = 1024;
constexpr auto kMaxImageCacheBytes = 64LL * 1024 * 1024;
const auto kActivePacksKey = u"extera/icons/activePacks"_q;

struct ZipEntry {
	QString name;
	quint64 compressed = 0;
	quint64 uncompressed = 0;
	bool directory = false;
};

struct ParsedPack {
	PackInfo info;
	QMap<QString, QString> icons;
};

struct Archive {
	QString path;
	QMap<QString, ZipEntry> entries;
	ParsedPack pack;
};

struct CacheEntry {
	QString packId;
	QString resourceName;
	QSize size;
	QImage image;
};

struct RegistryEntry {
	QString packId;
	QString relativePath;
};

QMutex CacheMutex;
QVector<CacheEntry> ImageCache;
QHash<QString, RegistryEntry> ActiveResourceFiles;
bool RegistryReady = false;
rpl::event_stream<> PackChanges;

QString PacksDirectory() {
	return QStandardPaths::writableLocation(
		QStandardPaths::AppDataLocation) + u"/icon_packs"_q;
}

bool ValidPackId(const QString &id) {
	static const auto pattern = QRegularExpression(
		u"^[A-Za-z0-9_.-]{1,128}$"_q);
	return pattern.match(id).hasMatch()
		&& id != u"."_q
		&& id != u".."_q
		&& !id.contains(u".."_q);
}

bool ValidResourceName(const QString &name) {
	static const auto pattern = QRegularExpression(
		u"^[A-Za-z0-9_]{1,128}$"_q);
	return pattern.match(name).hasMatch();
}

bool SafeRelativePath(const QString &path) {
	if (path.isEmpty()
		|| path.startsWith(QLatin1Char('/'))
		|| path.startsWith(QLatin1Char('\\'))
		|| path.contains(QLatin1Char('\\'))
		|| path.contains(QLatin1Char(':'))
		|| path.contains(QChar::Null)
		|| QDir::isAbsolutePath(path)) {
		return false;
	}
	static const auto reservedDeviceName = QRegularExpression(
		u"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$"_q,
		QRegularExpression::CaseInsensitiveOption);
	const auto parts = path.split(QLatin1Char('/'), Qt::KeepEmptyParts);
	return !parts.isEmpty() && ranges::all_of(parts, [&](const QString &part) {
		if (part.isEmpty()
			|| part == u"."_q
			|| part == u".."_q
			|| part.endsWith(u'.')
			|| part.endsWith(u' ')
			|| ranges::any_of(part, [](QChar c) {
				return c.category() == QChar::Other_Control
					|| c == u'<'
					|| c == u'>'
					|| c == u'"'
					|| c == u'|'
					|| c == u'?'
					|| c == u'*';
			})) {
			return false;
		}
		const auto stem = part.section(u'.', 0, 0).trimmed();
		return !reservedDeviceName.match(stem).hasMatch();
	});
}

bool SupportedImagePath(const QString &path) {
	const auto suffix = QFileInfo(path).suffix().toLower();
	return (suffix == u"png"_q)
		|| (suffix == u"webp"_q)
		|| (suffix == u"jpg"_q)
		|| (suffix == u"jpeg"_q)
		|| (suffix == u"svg"_q);
}

bool HasUniqueJsonObjectKeys(const QByteArray &json) {
	struct Container final {
		bool object = false;
		bool expectKey = false;
		QSet<QString> keys;
	};
	auto containers = std::vector<Container>();
	for (auto i = 0; i < json.size(); ++i) {
		const auto c = json[i];
		if (c == '"') {
			const auto start = i;
			for (++i; i < json.size(); ++i) {
				if (json[i] == '\\') {
					++i;
				} else if (json[i] == '"') {
					break;
				}
			}
			if (i >= json.size()) {
				return false;
			}
			if (!containers.empty()
				&& containers.back().object
				&& containers.back().expectKey) {
				auto wrapped = QByteArray("{\"key\":")
					+ json.mid(start, i - start + 1)
					+ '}';
				const auto parsed = QJsonDocument::fromJson(wrapped);
				if (!parsed.isObject()) {
					return false;
				}
				const auto key = parsed.object().value(u"key"_q).toString();
				if (containers.back().keys.contains(key)) {
					return false;
				}
				containers.back().keys.insert(key);
				containers.back().expectKey = false;
			}
		} else if (c == '{' || c == '[') {
			if (containers.size() >= 128) {
				return false;
			}
			containers.push_back({ .object = (c == '{'), .expectKey = (c == '{') });
		} else if ((c == '}' || c == ']') && !containers.empty()) {
			containers.pop_back();
		} else if (c == ',' && !containers.empty() && containers.back().object) {
			containers.back().expectKey = true;
		}
	}
	return containers.empty();
}

bool SafeSvg(const QByteArray &svg) {
	const auto text = QString::fromUtf8(svg);
	static const auto activeMarkup = QRegularExpression(
		u"<!\\s*(?:DOCTYPE|ENTITY)\\b|<\\s*(?:[A-Za-z_][\\w.-]*:)?(?:script|foreignObject|animate(?:Transform|Motion)?|set)\\b|<\\?xml-stylesheet\\b|\\son[a-z][\\w.-]*\\s*="_q,
		QRegularExpression::CaseInsensitiveOption);
	if (activeMarkup.match(text).hasMatch()) {
		return false;
	}
	static const auto href = QRegularExpression(
		u"(?:xlink:)?href\\s*=\\s*(?:\"([^\"]*)\"|'([^']*)')"_q,
		QRegularExpression::CaseInsensitiveOption);
	for (auto i = href.globalMatch(text); i.hasNext();) {
		const auto match = i.next();
		const auto value = (match.captured(1).isEmpty()
			? match.captured(2)
			: match.captured(1)).trimmed();
		if (!value.isEmpty()
			&& !value.startsWith(QLatin1Char('#'))
			&& !value.startsWith(u"data:image/png;base64,"_q, Qt::CaseInsensitive)
			&& !value.startsWith(u"data:image/jpeg;base64,"_q, Qt::CaseInsensitive)
			&& !value.startsWith(u"data:image/webp;base64,"_q, Qt::CaseInsensitive)) {
			return false;
		}
	}
	static const auto externalCss = QRegularExpression(
		u"url\\(|@import\\b"_q,
		QRegularExpression::CaseInsensitiveOption);
	return !externalCss.match(text).hasMatch();
}

QString ZipError(QString message) {
	return u"Invalid .icons archive: "_q + std::move(message);
}

// Minizip's default Windows fopen path conversion is locale-dependent. These
// callbacks keep the original Unicode QFile path and give minizip a binary
// seekable stream on every platform.
voidpf ZCALLBACK OpenZipFile(voidpf opaque, const void*, int mode) {
	if (mode & ZLIB_FILEFUNC_MODE_WRITE) {
		return nullptr;
	}
	const auto path = static_cast<const QString*>(opaque);
	auto file = std::make_unique<QFile>(*path);
	if (!file->open(QIODevice::ReadOnly)) {
		return nullptr;
	}
	return file.release();
}

uLong ZCALLBACK ReadZipFile(voidpf, voidpf stream, void *buffer, uLong size) {
	const auto file = static_cast<QFile*>(stream);
	const auto count = file->read(static_cast<char*>(buffer), qint64(size));
	return (count < 0) ? 0 : uLong(count);
}

uLong ZCALLBACK WriteZipFile(voidpf, voidpf, const void*, uLong) {
	return 0;
}

ZPOS64_T ZCALLBACK TellZipFile(voidpf, voidpf stream) {
	return ZPOS64_T(static_cast<QFile*>(stream)->pos());
}

long ZCALLBACK SeekZipFile(
		voidpf,
		voidpf stream,
		ZPOS64_T offset,
		int origin) {
	auto file = static_cast<QFile*>(stream);
	auto target = qint64(offset);
	switch (origin) {
	case ZLIB_FILEFUNC_SEEK_CUR:
		target += file->pos();
		break;
	case ZLIB_FILEFUNC_SEEK_END:
		target += file->size();
		break;
	case ZLIB_FILEFUNC_SEEK_SET:
		break;
	default:
		return -1;
	}
	return file->seek(target) ? 0 : -1;
}

int ZCALLBACK CloseZipFile(voidpf, voidpf stream) {
	delete static_cast<QFile*>(stream);
	return 0;
}

int ZCALLBACK ErrorZipFile(voidpf, voidpf stream) {
	return static_cast<QFile*>(stream)->error() != QFileDevice::NoError;
}

unzFile OpenZip(const QString &path) {
	static_assert(sizeof(QFile) > 0);
	auto functions = zlib_filefunc64_def();
	functions.zopen64_file = OpenZipFile;
	functions.zread_file = ReadZipFile;
	functions.zwrite_file = WriteZipFile;
	functions.ztell64_file = TellZipFile;
	functions.zseek64_file = SeekZipFile;
	functions.zclose_file = CloseZipFile;
	functions.zerror_file = ErrorZipFile;
	functions.opaque = const_cast<QString*>(&path);
	return unzOpen2_64(nullptr, &functions);
}

bool ReadCurrentEntry(
		unzFile zip,
		const QString &name,
		quint64 limit,
		QByteArray *result) {
	const auto nameBytes = name.toUtf8();
	if (unzLocateFile(zip, nameBytes.constData(), 1) != UNZ_OK) {
		return false;
	}
	auto info = unz_file_info64();
	if (unzGetCurrentFileInfo64(
			zip,
			&info,
			nullptr,
			0,
			nullptr,
			0,
			nullptr,
			0) != UNZ_OK
		|| info.uncompressed_size > limit
		|| info.uncompressed_size > quint64(std::numeric_limits<int>::max())) {
		return false;
	}
	if (unzOpenCurrentFile(zip) != UNZ_OK) {
		return false;
	}
	result->clear();
	result->reserve(int(info.uncompressed_size));
	auto buffer = std::array<char, 32 * 1024>();
	auto ok = true;
	while (true) {
		const auto count = unzReadCurrentFile(zip, buffer.data(), unsigned(buffer.size()));
		if (count < 0) {
			ok = false;
			break;
		} else if (!count) {
			break;
		}
		if (quint64(result->size()) + quint64(count) > limit) {
			ok = false;
			break;
		}
		result->append(buffer.data(), int(count));
	}
	if (unzCloseCurrentFile(zip) != UNZ_OK) {
		ok = false;
	}
	return ok && quint64(result->size()) == info.uncompressed_size;
}

bool ParseMetadata(const QByteArray &bytes, ParsedPack *parsed, QString *error) {
	if (bytes.isEmpty() || bytes.size() > kMaxMetadataBytes) {
		*error = ZipError(u"metadata.json is missing, empty, or too large."_q);
		return false;
	}
	if (!HasUniqueJsonObjectKeys(bytes)) {
		*error = ZipError(u"metadata.json contains duplicate keys or malformed strings."_q);
		return false;
	}
	auto parseError = QJsonParseError();
	const auto document = QJsonDocument::fromJson(bytes, &parseError);
	if (parseError.error != QJsonParseError::NoError || !document.isObject()) {
		*error = ZipError(u"metadata.json is not a valid JSON object."_q);
		return false;
	}
	const auto root = document.object();
	const auto packName = root.value(u"packName"_q).toString().trimmed();
	const auto packId = root.value(u"packId"_q).toString().trimmed();
	const auto author = root.value(u"author"_q).toString(u"Unknown"_q).trimmed();
	const auto version = root.value(u"version"_q).toString(u"1.0"_q).trimmed();
	const auto iconsValue = root.value(u"icons"_q);
	if (!ValidPackId(packId)
		|| packName.isEmpty()
		|| packName.size() > 128
		|| author.size() > 128
		|| version.size() > 64
		|| !iconsValue.isObject()
		|| iconsValue.toObject().isEmpty()) {
		*error = ZipError(u"metadata.json has invalid pack fields."_q);
		return false;
	}
	parsed->info.id = packId;
	parsed->info.name = packName;
	parsed->info.author = author.isEmpty() ? u"Unknown"_q : author;
	parsed->info.version = version.isEmpty() ? u"1.0"_q : version;
	const auto icons = iconsValue.toObject();
	if (icons.size() > int(kMaxEntries)) {
		*error = ZipError(u"metadata.json contains too many icons."_q);
		return false;
	}
	auto resourceNames = QSet<QString>();
	for (auto i = icons.begin(); i != icons.end(); ++i) {
		const auto name = i.key();
		const auto path = i.value().toString();
		if (!ValidResourceName(name)
			|| resourceNames.contains(name.toCaseFolded())
			|| !SafeRelativePath(path)
			|| !SupportedImagePath(path)) {
			*error = ZipError(u"metadata.json contains an invalid icon mapping."_q);
			return false;
		}
		resourceNames.insert(name.toCaseFolded());
		parsed->icons.insert(name, path);
	}
	parsed->info.resources = parsed->icons.keys();
	return true;
}

bool BuildArchiveIndex(const QString &path, Archive *archive, QString *error) {
	const auto fileInfo = QFileInfo(path);
	if (!fileInfo.isFile()
		|| fileInfo.size() <= 0
		|| fileInfo.size() > kMaxArchiveBytes) {
		*error = ZipError(u"archive file size is outside the supported range."_q);
		return false;
	}
	auto zip = OpenZip(fileInfo.absoluteFilePath());
	if (!zip) {
		*error = ZipError(u"file is not a readable ZIP archive."_q);
		return false;
	}
	const auto finish = gsl::finally([&] { unzClose(zip); });
	auto global = unz_global_info64();
	if (unzGetGlobalInfo64(zip, &global) != UNZ_OK
		|| global.number_entry == 0
		|| global.number_entry > kMaxEntries) {
		*error = ZipError(u"archive entry count is invalid."_q);
		return false;
	}
	quint64 totalUnpacked = 0;
	auto archivePaths = QSet<QString>();
	auto status = unzGoToFirstFile(zip);
	for (quint64 index = 0; index != global.number_entry; ++index) {
		if (status != UNZ_OK) {
			*error = ZipError(u"archive directory is corrupted."_q);
			return false;
		}
		auto info = unz_file_info64();
		if (unzGetCurrentFileInfo64(
				zip,
				&info,
				nullptr,
				0,
				nullptr,
				0,
				nullptr,
				0) != UNZ_OK
			|| info.size_filename == 0
			|| info.size_filename > 1024
			|| info.compressed_size > quint64(fileInfo.size())
			|| info.uncompressed_size > kMaxEntryUnpacked) {
			*error = ZipError(u"archive contains an invalid or oversized entry."_q);
			return false;
		}
		auto nameBytes = QByteArray(int(info.size_filename) + 1, Qt::Uninitialized);
		if (unzGetCurrentFileInfo64(
				zip,
				&info,
				nameBytes.data(),
				unsigned(nameBytes.size()),
				nullptr,
				0,
				nullptr,
				0) != UNZ_OK) {
			*error = ZipError(u"archive filename could not be read."_q);
			return false;
		}
		const auto rawName = QByteArray(nameBytes.constData(), int(info.size_filename));
		const auto name = QString::fromUtf8(rawName);
		const auto directory = name.endsWith(QLatin1Char('/'));
		const auto safeName = directory
			? name.left(name.size() - 1)
			: name;
		const auto rawSafeName = directory
			? rawName.left(rawName.size() - 1)
			: rawName;
		if (safeName.toUtf8() != rawSafeName
			|| !SafeRelativePath(safeName)) {
			*error = ZipError(u"archive contains an unsafe path."_q);
			return false;
		}
		const auto mode = (info.external_fa >> 16) & 0170000;
		if ((mode != 0)
			&& (mode != 0100000)
			&& (mode != 0040000)) {
			*error = ZipError(u"links and special filesystem entries are not allowed in icon packs."_q);
			return false;
		}
		if ((directory && mode == 0100000)
			|| (!directory && mode == 0040000)) {
			*error = ZipError(u"archive entry type does not match its path."_q);
			return false;
		}
		if (info.uncompressed_size > 0
			&& (info.compressed_size == 0
				|| info.uncompressed_size
					> info.compressed_size * kMaxCompressionRatio)) {
			*error = ZipError(u"archive compression ratio exceeds the safety limit."_q);
			return false;
		}
		if (totalUnpacked > kMaxTotalUnpacked - info.uncompressed_size) {
			*error = ZipError(u"archive expands beyond the safety limit."_q);
			return false;
		}
		totalUnpacked += info.uncompressed_size;
		const auto duplicateKey = safeName.toCaseFolded();
		if (archivePaths.contains(duplicateKey)) {
			*error = ZipError(u"archive contains duplicate or case-colliding paths."_q);
			return false;
		}
		archivePaths.insert(duplicateKey);
		if (!directory) {
			archive->entries.insert(duplicateKey, {
				.name = safeName,
				.compressed = info.compressed_size,
				.uncompressed = info.uncompressed_size,
			});
		}
		status = unzGoToNextFile(zip);
	}
	if (!archive->entries.contains(QString::fromLatin1(kMetadataName))) {
		*error = ZipError(u"root metadata.json is missing."_q);
		return false;
	}
	QByteArray metadata;
	if (!ReadCurrentEntry(zip, QString::fromLatin1(kMetadataName), kMaxMetadataBytes, &metadata)
		|| !ParseMetadata(metadata, &archive->pack, error)) {
		if (error->isEmpty()) {
			*error = ZipError(u"metadata.json could not be read."_q);
		}
		return false;
	}
	auto validatedSvgPaths = QSet<QString>();
	for (auto i = archive->pack.icons.cbegin(); i != archive->pack.icons.cend(); ++i) {
		const auto entry = archive->entries.constFind(i.value().toCaseFolded());
		if (entry == archive->entries.cend() || entry->directory) {
			*error = ZipError(u"an icon file referenced by metadata.json is missing."_q);
			return false;
		}
		const auto svgPathKey = i.value().toCaseFolded();
		if (QFileInfo(i.value()).suffix().compare(u"svg"_q, Qt::CaseInsensitive) == 0
			&& !validatedSvgPaths.contains(svgPathKey)) {
			QByteArray svg;
			if (!ReadCurrentEntry(zip, i.value(), kMaxEntryUnpacked, &svg)
				|| !SafeSvg(svg)) {
				*error = ZipError(u"SVG icons must not contain scripts, entities, or external resources."_q);
				return false;
			}
			validatedSvgPaths.insert(svgPathKey);
		}
	}
	archive->path = fileInfo.absoluteFilePath();
	return true;
}

QByteArray MetadataBytes(const ParsedPack &pack) {
	auto root = QJsonObject();
	root.insert(u"schemaVersion"_q, 1);
	root.insert(u"packName"_q, pack.info.name);
	root.insert(u"packId"_q, pack.info.id);
	root.insert(u"author"_q, pack.info.author);
	root.insert(u"version"_q, pack.info.version);
	auto icons = QJsonObject();
	for (auto i = pack.icons.cbegin(); i != pack.icons.cend(); ++i) {
		icons.insert(i.key(), i.value());
	}
	root.insert(u"icons"_q, icons);
	return QJsonDocument(root).toJson(QJsonDocument::Indented);
}

QString PackDirectory(const QString &id) {
	return QDir(PacksDirectory()).filePath(id);
}

bool RenameSibling(const QString &from, const QString &to) {
	const auto parent = QFileInfo(from).absolutePath();
	return parent == QFileInfo(to).absolutePath()
		&& QDir(parent).rename(QFileInfo(from).fileName(), QFileInfo(to).fileName());
}

bool IsInstalled(const QString &id) {
	const auto directory = QFileInfo(PackDirectory(id));
	const auto metadata = QFileInfo(
		QDir(directory.absoluteFilePath()).filePath(u"metadata.json"_q));
	return ValidPackId(id)
		&& directory.isDir()
		&& !directory.isSymLink()
		&& metadata.isFile()
		&& !metadata.isSymLink();
}

bool LoadInstalledPack(const QString &id, ParsedPack *pack) {
	if (!IsInstalled(id)) {
		return false;
	}
	QFile file(PackDirectory(id) + u"/metadata.json"_q);
	if (!file.open(QIODevice::ReadOnly) || file.size() > kMaxMetadataBytes) {
		return false;
	}
	QString error;
	if (!ParseMetadata(file.readAll(), pack, &error) || pack->info.id != id) {
		return false;
	}
	for (auto i = pack->icons.cbegin(); i != pack->icons.cend(); ++i) {
		const auto path = QFileInfo(QDir(PackDirectory(id)).filePath(i.value())).canonicalFilePath();
		const auto root = QFileInfo(PackDirectory(id)).canonicalFilePath() + QDir::separator();
		if (path.isEmpty() || !path.startsWith(root, Qt::CaseSensitive) || !QFileInfo(path).isFile()) {
			return false;
		}
	}
	return true;
}

void EnsureRegistry() {
	if (RegistryReady) {
		return;
	}
	ActiveResourceFiles.clear();
	QSettings settings;
	const auto requested = settings.value(kActivePacksKey).toStringList();
	for (const auto &id : requested) {
		auto pack = ParsedPack();
		if (!ValidPackId(id) || !LoadInstalledPack(id, &pack)) {
			continue;
		}
		for (auto i = pack.icons.cbegin(); i != pack.icons.cend(); ++i) {
			if (!ActiveResourceFiles.contains(i.key())) {
				ActiveResourceFiles.insert(i.key(), { id, i.value() });
			}
		}
	}
	RegistryReady = true;
}

void NotifyChanged() {
	crl::on_main(&Core::App(), [] {
		PackChanges.fire({});
	});
}

bool SaveEntry(unzFile zip, const QString &name, const QString &root) {
	QByteArray bytes;
	if (!ReadCurrentEntry(zip, name, kMaxEntryUnpacked, &bytes)) {
		return false;
	}
	const auto destination = QDir(root).filePath(name);
	const auto parent = QFileInfo(destination).absolutePath();
	if (!QDir().mkpath(parent)) {
		return false;
	}
	auto file = QSaveFile(destination);
	if (!file.open(QIODevice::WriteOnly)
		|| file.write(bytes) != bytes.size()
		|| !file.commit()) {
		return false;
	}
	return true;
}

bool ExtractPack(const Archive &archive, const QString &target, QString *error) {
	auto zip = OpenZip(archive.path);
	if (!zip) {
		*error = ZipError(u"archive could not be reopened for installation."_q);
		return false;
	}
	const auto finish = gsl::finally([&] { unzClose(zip); });
	for (auto i = archive.pack.icons.cbegin(); i != archive.pack.icons.cend(); ++i) {
		if (!SaveEntry(zip, i.value(), target)) {
			*error = ZipError(u"icon data could not be extracted safely."_q);
			return false;
		}
	}
	auto metadata = QSaveFile(QDir(target).filePath(QString::fromLatin1(kMetadataName)));
	const auto serialized = MetadataBytes(archive.pack);
	if (!metadata.open(QIODevice::WriteOnly)
		|| metadata.write(serialized) != serialized.size()
		|| !metadata.commit()) {
		*error = u"Icon pack metadata could not be stored."_q;
		return false;
	}
	return true;
}

QImage DecodeIcon(const QString &path, QSize target) {
	if (target.isEmpty()) {
		target = QSize(96, 96);
	}
	if (target.width() <= 0
		|| target.height() <= 0
		|| target.width() > kMaxRenderedSide
		|| target.height() > kMaxRenderedSide) {
		return {};
	}
	const auto suffix = QFileInfo(path).suffix().toLower();
	if (suffix == u"svg"_q) {
		auto file = QFile(path);
		if (!file.open(QIODevice::ReadOnly)
			|| file.size() > kMaxEntryUnpacked) {
			return {};
		}
		const auto bytes = file.readAll();
		if (!SafeSvg(bytes)) {
			return {};
		}
		auto renderer = QSvgRenderer(bytes);
		if (!renderer.isValid()) {
			return {};
		}
		auto result = QImage(target, QImage::Format_ARGB32_Premultiplied);
		result.fill(Qt::transparent);
		auto painter = QPainter(&result);
		renderer.render(&painter, QRectF(QPointF(0, 0), QSizeF(target)));
		return result;
	}
	auto reader = QImageReader(path);
	const auto source = reader.size();
	if (!source.isValid()
		|| qint64(source.width()) * source.height() > kMaxImagePixels) {
		return {};
	}
	reader.setAutoTransform(true);
	reader.setScaledSize(source.scaled(target, Qt::KeepAspectRatio));
	const auto image = reader.read();
	return image.isNull()
		? QImage()
		: image.scaled(target, Qt::KeepAspectRatio, Qt::SmoothTransformation);
}

QStringList NormalizeActive(const QStringList &requested) {
	const auto installed = Installed();
	auto valid = QSet<QString>();
	for (const auto &pack : installed) {
		valid.insert(pack.id);
	}
	auto result = QStringList();
	for (const auto &id : requested) {
		if (valid.contains(id) && !result.contains(id)) {
			result.push_back(id);
		}
	}
	return result;
}

} // namespace

OperationResult Inspect(const QString &archivePath) {
	auto archive = Archive();
	auto error = QString();
	if (!BuildArchiveIndex(archivePath, &archive, &error)) {
		return { .error = std::move(error) };
	}
	return { .pack = archive.pack.info };
}

OperationResult Install(const QString &archivePath) {
	auto archive = Archive();
	auto error = QString();
	if (!BuildArchiveIndex(archivePath, &archive, &error)) {
		return { .error = std::move(error) };
	}
	const auto parentPath = PacksDirectory();
	if (!QDir().mkpath(parentPath)) {
		return { .error = u"Icon pack storage directory could not be created."_q };
	}
	const auto id = archive.pack.info.id;
	const auto suffix = QUuid::createUuid().toString(QUuid::WithoutBraces);
	const auto staging = QDir(parentPath).filePath(u"."_q + id + u".install-"_q + suffix);
	const auto backup = QDir(parentPath).filePath(u"."_q + id + u".backup-"_q + suffix);
	if (!QDir().mkpath(staging)) {
		return { .error = u"Temporary icon pack directory could not be created."_q };
	}
	if (!ExtractPack(archive, staging, &error)) {
		QDir(staging).removeRecursively();
		return { .error = std::move(error) };
	}
	const auto target = PackDirectory(id);
	const auto hasOld = QFileInfo(target).exists();
	if (hasOld) {
		auto previous = ParsedPack();
		if (!LoadInstalledPack(id, &previous)) {
			QDir(staging).removeRecursively();
			return { .error = u"The existing path is not a valid icon pack owned by this manager."_q };
		}
	}
	if (hasOld && !RenameSibling(target, backup)) {
		QDir(staging).removeRecursively();
		return { .error = u"The existing icon pack could not be backed up."_q };
	}
	if (!RenameSibling(staging, target)) {
		if (hasOld) {
			RenameSibling(backup, target);
		}
		QDir(staging).removeRecursively();
		return { .error = u"The new icon pack could not be installed."_q };
	}
	if (hasOld) {
		QDir(backup).removeRecursively();
	}
	ClearCache();
	NotifyChanged();
	return { .pack = archive.pack.info };
}

std::vector<PackInfo> Installed() {
	auto result = std::vector<PackInfo>();
	const auto directory = QDir(PacksDirectory());
	for (const auto &entry : directory.entryInfoList(
			QDir::Dirs | QDir::NoDotAndDotDot | QDir::Hidden)) {
		auto parsed = ParsedPack();
		if (LoadInstalledPack(entry.fileName(), &parsed)) {
			result.push_back(std::move(parsed.info));
		}
	}
	std::ranges::sort(result, {}, &PackInfo::name);
	return result;
}

QStringList ActivePacks() {
	QSettings settings;
	const auto saved = settings.value(kActivePacksKey).toStringList();
	return NormalizeActive(saved);
}

bool SetActivePacks(QStringList ids) {
	const auto active = NormalizeActive(ids);
	if (active.size() != ids.size()) {
		return false;
	}
	QSettings settings;
	settings.setValue(kActivePacksKey, active);
	settings.sync();
	if (settings.status() != QSettings::NoError) {
		return false;
	}
	ClearCache();
	NotifyChanged();
	return true;
}

bool SetPackActive(const QString &id, bool active) {
	if (!ValidPackId(id) || !IsInstalled(id)) {
		return false;
	}
	auto ids = ActivePacks();
	ids.removeAll(id);
	if (active) {
		ids.prepend(id);
	}
	return SetActivePacks(std::move(ids));
}

bool Remove(const QString &id) {
	if (!ValidPackId(id)) {
		return false;
	}
	const auto target = PackDirectory(id);
	if (!QFileInfo(target).exists()) {
		return true;
	}
	auto pack = ParsedPack();
	if (!LoadInstalledPack(id, &pack)) {
		return false;
	}
	const auto backup = target + u".remove-"_q
		+ QUuid::createUuid().toString(QUuid::WithoutBraces);
	if (!RenameSibling(target, backup)) {
		return false;
	}
	auto ids = ActivePacks();
	ids.removeAll(id);
	const auto saved = SetActivePacks(std::move(ids));
	if (!saved) {
		RenameSibling(backup, target);
		return false;
	}
	QDir(backup).removeRecursively();
	ClearCache();
	NotifyChanged();
	return true;
}

QImage Resolve(const QString &resourceName, QSize targetSize) {
	if (!ValidResourceName(resourceName)) {
		return {};
	}
	const auto cacheSize = targetSize.isEmpty() ? QSize(96, 96) : targetSize;
	RegistryEntry resolved;
	{
		const auto lock = QMutexLocker(&CacheMutex);
		EnsureRegistry();
		const auto cached = ranges::find_if(ImageCache, [&](const CacheEntry &entry) {
			return entry.resourceName == resourceName && entry.size == cacheSize;
		});
		if (cached != ImageCache.cend()) {
			return cached->image;
		}
		const auto found = ActiveResourceFiles.constFind(resourceName);
		if (found == ActiveResourceFiles.cend()) {
			return {};
		}
		resolved = found.value();
	}
	const auto packRoot = QFileInfo(PackDirectory(resolved.packId)).canonicalFilePath();
	const auto path = QFileInfo(
		QDir(packRoot).filePath(resolved.relativePath)).canonicalFilePath();
	if (packRoot.isEmpty()
		|| path.isEmpty()
		|| !path.startsWith(packRoot + QDir::separator(), Qt::CaseSensitive)
		|| !QFileInfo(path).isFile()) {
		return {};
	}
	auto image = DecodeIcon(path, cacheSize);
	if (image.isNull()) {
		return {};
	}
	{
		const auto lock = QMutexLocker(&CacheMutex);
		auto imageCacheBytes = qint64(0);
		for (const auto &entry : ImageCache) {
			imageCacheBytes += entry.image.sizeInBytes();
		}
		while (!ImageCache.isEmpty()
			&& (ImageCache.size() >= 512
				|| imageCacheBytes + image.sizeInBytes() > kMaxImageCacheBytes)) {
			imageCacheBytes -= ImageCache.front().image.sizeInBytes();
			ImageCache.removeFirst();
		}
		ImageCache.push_back({ resolved.packId, resourceName, cacheSize, image });
	}
	return image;
}

bool Paint(QPainter &painter, const QString &resourceName, const QRectF &target) {
	if (!target.isValid() || target.isEmpty()) {
		return false;
	}
	const auto dpr = painter.device() ? painter.device()->devicePixelRatioF() : 1.0;
	const auto size = QSize(
		qBound(1, qCeil(target.width() * dpr), kMaxRenderedSide),
		qBound(1, qCeil(target.height() * dpr), kMaxRenderedSide));
	const auto image = Resolve(resourceName, size);
	if (image.isNull()) {
		return false;
	}
	painter.drawImage(target, image);
	return true;
}

void ClearCache() {
	const auto lock = QMutexLocker(&CacheMutex);
	ImageCache.clear();
	ActiveResourceFiles.clear();
	RegistryReady = false;
}

rpl::producer<> Changes() {
	return PackChanges.events();
}

} // namespace Extera::IconPacks

