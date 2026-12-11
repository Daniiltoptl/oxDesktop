#include "extera/extera_ocr_assets.h"

#include "core/application.h"
#include "lang/lang_keys.h"
#include "ui/layers/generic_box.h"
#include "ui/painter.h"
#include "ui/widgets/buttons.h"
#include "ui/widgets/labels.h"
#include "ui/wrap/vertical_layout.h"
#include "window/window_session_controller.h"
#include "styles/style_boxes.h"
#include "styles/style_layers.h"
#include "styles/style_widgets.h"

#include <QtCore/QCoreApplication>
#include <QtCore/QCryptographicHash>
#include <QtCore/QDir>
#include <QtCore/QDirIterator>
#include <QtCore/QElapsedTimer>
#include <QtCore/QFile>
#include <QtCore/QFileInfo>
#include <QtCore/QPointer>
#include <QtCore/QProcess>
#include <QtCore/QSaveFile>
#include <QtCore/QTemporaryDir>
#include <QtCore/QUrl>
#include <QtNetwork/QNetworkAccessManager>
#include <QtNetwork/QNetworkProxy>
#include <QtNetwork/QNetworkReply>
#include <QtNetwork/QNetworkRequest>

#include <algorithm>
#include <memory>
#include <vector>

namespace Extera::Ocr {
namespace {

// Official upstream sources only: RapidOcrOnnx release (RapidAI), PaddleOCR
// models and dictionaries (HuggingFace), and the official standalone 7-Zip
// extractor used to unpack the upstream archive.
struct Component {
	enum class Kind {
		File,
		RapidBinary,
		Keys,
	};

	QString display;
	QString url;
	QString sha256;
	qint64 size = 0;
	Kind kind = Kind::File;
	QString target;

	[[nodiscard]] bool valid() const {
		return !url.isEmpty() && sha256.size() == 64 && size > 0;
	}
};

[[nodiscard]] std::vector<Component> Components() {
	return {
		{
			u"7zr.exe"_q,
			u"https://www.7-zip.org/a/7zr.exe"_q,
			u"256feca8e274e5da655e2a284fabafd9f554365eb164862089dacd4e8276d282"_q,
			602624,
			Component::Kind::File,
			u"7zr.exe"_q,
		},
		{
			u"RapidOcrOnnx 1.2.3"_q,
			u"https://github.com/RapidAI/RapidOcrOnnx/releases/download/1.2.3/windows-bin-vs2022-mt.7z"_q,
			u"f7c768b842aa950586ef93b7230c1dcba4397adce7911e95fd87536d7c340ded"_q,
			12566596,
			Component::Kind::RapidBinary,
			u"RapidOcrOnnx.exe"_q,
		},
		{
			u"det.onnx"_q,
			u"https://huggingface.co/monkt/paddleocr-onnx/resolve/main/detection/v3/det.onnx"_q,
			u"ee40e80071ba3a320d4efda75f3e22047a7d049e9bf7bcaaf9daea23fc21b935"_q,
			2429873,
			Component::Kind::File,
			u"models/det.onnx"_q,
		},
		{
			u"cls.onnx"_q,
			u"https://huggingface.co/monkt/paddleocr-onnx/resolve/main/preprocessing/textline-orientation/PP-LCNet_x1_0_textline_ori.onnx"_q,
			u"34ec07c0bcd591da2ae6651924a1d8fb85f7ca60ac9a58ac417ecf12a5fc1e1a"_q,
			6774157,
			Component::Kind::File,
			u"models/cls.onnx"_q,
		},
		{
			u"cyr_rec.onnx"_q,
			u"https://huggingface.co/PaddlePaddle/cyrillic_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx"_q,
			u"5371ee1ddaa7983cc62d0818d99e982b6804638c85e4f960d59a574094e172e5"_q,
			8048799,
			Component::Kind::File,
			u"models/cyr_rec.onnx"_q,
		},
		{
			u"latin_rec.onnx"_q,
			u"https://huggingface.co/PaddlePaddle/latin_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.onnx"_q,
			u"7888113072263cb471b93f66dd5e2ad70548dc526fa1ace760d0d973dd121498"_q,
			8042023,
			Component::Kind::File,
			u"models/latin_rec.onnx"_q,
		},
		{
			u"cyr_keys.txt"_q,
			u"https://huggingface.co/PaddlePaddle/cyrillic_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.yml"_q,
			u"5c76cc91fa98410178a09f498db10050d0ec1634a660053d3005ab7be581f501"_q,
			6991,
			Component::Kind::Keys,
			u"models/cyr_keys.txt"_q,
		},
		{
			u"latin_keys.txt"_q,
			u"https://huggingface.co/PaddlePaddle/latin_PP-OCRv5_mobile_rec_onnx/resolve/main/inference.yml"_q,
			u"0bbe984570f597af3638e50bdf2e8276f3ab26a61966096538b3b0d1849f5c84"_q,
			6817,
			Component::Kind::Keys,
			u"models/latin_keys.txt"_q,
		},
	};
}

[[nodiscard]] QString CandidateDir(const QString &path) {
	return path + u"/ocr"_q;
}

[[nodiscard]] QString RuntimeDir() {
	const auto candidates = QStringList{
		CandidateDir(QCoreApplication::applicationDirPath()),
		CandidateDir(cWorkingDir()),
	};
	for (const auto &dir : candidates) {
		QDir().mkpath(dir);
		auto test = QFile(dir + u"/.write_test"_q);
		if (test.open(QIODevice::WriteOnly)) {
			test.close();
			test.remove();
			return dir;
		}
	}
	return candidates.front();
}

[[nodiscard]] QString TargetPath(const QString &relative) {
	return RuntimeDir() + '/' + relative;
}

[[nodiscard]] bool RuntimeInstalled() {
	const auto check = [&](const QString &relative) {
		const auto info = QFileInfo(TargetPath(relative));
		return info.exists() && info.size() > 0;
	};
	return check(u"RapidOcrOnnx.exe"_q)
		&& check(u"models/det.onnx"_q)
		&& check(u"models/cls.onnx"_q)
		&& check(u"models/cyr_rec.onnx"_q)
		&& check(u"models/latin_rec.onnx"_q)
		&& check(u"models/cyr_keys.txt"_q)
		&& check(u"models/latin_keys.txt"_q);
}

[[nodiscard]] QString FormatMb(qint64 bytes) {
	return QString::number(bytes / (1024. * 1024.), 'f', 1);
}

[[nodiscard]] QString FormatEta(qint64 seconds) {
	if (seconds <= 0 || seconds > 24 * 3600) {
		return u"—"_q;
	}
	const auto minutes = seconds / 60;
	const auto rest = seconds % 60;
	return QString::number(minutes).rightJustified(2, u'0')
		+ u":"_q
		+ QString::number(rest).rightJustified(2, u'0');
}

[[nodiscard]] QString ParseKeysFile(const QByteArray &raw) {
	auto inDict = false;
	auto chars = QStringList();
	const auto lines = QString::fromUtf8(raw).split(u'\n');
	for (const auto &line : lines) {
		const auto trimmed = line.trimmed();
		if (trimmed == u"character_dict:"_q) {
			inDict = true;
			continue;
		}
		if (!inDict) {
			continue;
		}
		if (!line.startsWith(u"  - "_q)) {
			break;
		}
		auto value = line.mid(4);
		if (value.size() >= 2
			&& value.startsWith(u'\'')
			&& value.endsWith(u'\'')) {
			value = value.mid(1, value.size() - 2).replace(u"''"_q, u"'"_q);
		} else if (value.size() >= 2
			&& value.startsWith(u'"')
			&& value.endsWith(u'"')) {
			value = value.mid(1, value.size() - 2);
		}
		chars.push_back(value);
	}
	if (chars.isEmpty()) {
		return QString();
	}
	return chars.join(u'\n') + u'\n';
}

class InstallerState final {
public:
	std::weak_ptr<InstallerState> weak;

	QPointer<Ui::GenericBox> box;
	QPointer<Ui::FlatLabel> status;
	QPointer<Ui::FlatLabel> count;
	QPointer<Ui::FlatLabel> speed;
	QPointer<Ui::RpWidget> progress;
	QNetworkAccessManager *manager = nullptr;
	QNetworkReply *reply = nullptr;
	QProcess *process = nullptr;
	QSaveFile *file = nullptr;
	std::unique_ptr<QCryptographicHash> hash;
	std::vector<Component> components;
	QTemporaryDir temp;
	Fn<void(bool)> callback;
	QElapsedTimer timer;
	int index = 0;
	qint64 total = 0;
	qint64 done = 0;
	bool cancelled = false;
	bool finished = false;
	bool downloading = false;

	explicit InstallerState(Fn<void(bool)> done)
	: callback(std::move(done)) {
	}

	void updateLabels() {
		if (!status || finished) {
			return;
		}
		if (!components.empty()) {
			count->setText(
				tr::lng_oxd_ocr_assets_count(tr::now)
				+ u" "_q
				+ QString::number(index)
				+ u" / "_q
				+ QString::number(int(components.size())));
		}
		if (downloading && index < int(components.size())) {
			status->setText(
				tr::lng_oxd_ocr_assets_downloading(tr::now)
				+ u" "_q
				+ components[index].display);
		}
		const auto elapsed = timer.isValid() ? timer.elapsed() : 0;
		if (elapsed > 200 && done > 0) {
			const auto speedBytes = done * 1000 / std::max<qint64>(elapsed, 1);
			const auto remaining = (total > done && speedBytes > 0)
				? ((total - done) * 1000 / speedBytes)
				: 0;
			speed->setText(
				tr::lng_oxd_ocr_assets_speed(tr::now)
				+ u" "_q
				+ FormatMb(speedBytes)
				+ u" MB/s"_q
				+ u" В· "_q
				+ tr::lng_oxd_ocr_assets_left(tr::now)
				+ u" "_q
				+ FormatEta(remaining));
		}
		if (progress) {
			progress->update();
		}
	}

	void finish(bool ok) {
		if (finished) {
			return;
		}
		finished = true;
		downloading = false;
		cleanupNetwork();
		if (status) {
			status->setText(ok
				? tr::lng_oxd_ocr_assets_done(tr::now)
				: tr::lng_oxd_ocr_assets_failed(tr::now));
		}
		if (count && ok && !components.empty()) {
			count->setText(
				tr::lng_oxd_ocr_assets_count(tr::now)
				+ u" "_q
				+ QString::number(int(components.size()))
				+ u" / "_q
				+ QString::number(int(components.size())));
		}
		if (speed) {
			speed->setText(QString());
		}
		if (progress) {
			progress->update();
		}
		const auto callback = std::move(this->callback);
		if (callback) {
			callback(ok);
		}
	}

	void cancel() {
		if (finished) {
			return;
		}
		cancelled = true;
		finish(false);
	}

	void start() {
		if (finished || downloading) {
			return;
		}
		components = Components();
		index = 0;
		total = 0;
		done = 0;
		timer.start();
		for (const auto &component : components) {
			total += component.size;
		}
		status->setText(tr::lng_oxd_ocr_assets_preparing(tr::now));
		count->setText(QString());
		speed->setText(QString());
		manager = new QNetworkAccessManager(QCoreApplication::instance());
		manager->setProxy(QNetworkProxy(QNetworkProxy::NoProxy));
		downloadNext();
	}

	void cleanupNetwork() {
		if (file) {
			file->cancelWriting();
			delete file;
			file = nullptr;
		}
		hash = nullptr;
		if (reply) {
			reply->abort();
			reply->deleteLater();
			reply = nullptr;
		}
		if (process) {
			process->kill();
			process->deleteLater();
			process = nullptr;
		}
	}

	void downloadNext() {
		if (cancelled || finished) {
			return;
		}
		cleanupNetwork();
		if (index >= int(components.size())) {
			finish(true);
			return;
		}
		const auto &component = components[index];
		if (!component.valid()) {
			finish(false);
			return;
		}
		const auto temporary = temp.filePath(
			QString::number(index) + u"-"_q + component.target);
		QDir().mkpath(QFileInfo(temporary).absolutePath());
		file = new QSaveFile(temporary);
		if (!file->open(QIODevice::WriteOnly)) {
			finish(false);
			return;
		}
		hash = std::make_unique<QCryptographicHash>(QCryptographicHash::Sha256);
		downloading = true;
		updateLabels();

		auto request = QNetworkRequest(QUrl(component.url));
		request.setAttribute(
			QNetworkRequest::RedirectPolicyAttribute,
			QNetworkRequest::NoLessSafeRedirectPolicy);
		reply = manager->get(request);
		const auto weak = this->weak;
		QObject::connect(reply, &QNetworkReply::readyRead, [weak] {
			if (const auto self = weak.lock()) {
				self->readChunk();
			}
		});
		QObject::connect(reply, &QNetworkReply::finished, [weak] {
			if (const auto self = weak.lock()) {
				self->componentFinished();
			}
		});
	}

	void readChunk() {
		if (!reply || !file || cancelled) {
			return;
		}
		const auto chunk = reply->readAll();
		if (chunk.isEmpty()) {
			return;
		}
		if (file->write(chunk) != chunk.size()) {
			finish(false);
			return;
		}
		hash->addData(chunk);
		done += chunk.size();
		updateLabels();
	}

	void componentFinished() {
		const auto component = components[index];
		const auto reply = this->reply;
		this->reply = nullptr;
		if (!reply) {
			finish(false);
			return;
		}
		if (reply->error() != QNetworkReply::NoError) {
			reply->deleteLater();
			finish(false);
			return;
		}
		readChunk();
		reply->deleteLater();
		if (!file) {
			finish(false);
			return;
		}
		if (hash->result().toHex() != component.sha256) {
			file->cancelWriting();
			delete file;
			file = nullptr;
			finish(false);
			return;
		}
		const auto temporary = file->fileName();
		if (!file->commit()) {
			delete file;
			file = nullptr;
			finish(false);
			return;
		}
		delete file;
		file = nullptr;
		installComponent(component, temporary);
	}

	void installComponent(const Component &component, const QString &temporary) {
		const auto target = TargetPath(component.target);
		QDir().mkpath(QFileInfo(target).absolutePath());
		if (component.kind == Component::Kind::Keys) {
			auto raw = QFile(temporary);
			if (!raw.open(QIODevice::ReadOnly)) {
				finish(false);
				return;
			}
			const auto keys = ParseKeysFile(raw.readAll());
			if (keys.isEmpty()) {
				finish(false);
				return;
			}
			QFile::remove(target);
			auto out = QFile(target);
			if (!out.open(QIODevice::WriteOnly)) {
				finish(false);
				return;
			}
			out.write(keys.toUtf8());
			out.close();
			QFile::remove(temporary);
			advance();
			return;
		}
		if (component.kind == Component::Kind::RapidBinary) {
			extractRapid(component, temporary);
			return;
		}
		QFile::remove(target);
		if (!QFile::copy(temporary, target)) {
			finish(false);
			return;
		}
		QFile::remove(temporary);
		advance();
	}

	void extractRapid(const Component &component, const QString &archive) {
		const auto remover = TargetPath(u"7zr.exe"_q);
		if (!QFileInfo::exists(remover)) {
			finish(false);
			return;
		}
		const auto extractDir = temp.filePath(u"extract"_q);
		QDir().mkpath(extractDir);
		status->setText(tr::lng_oxd_ocr_assets_extracting(tr::now));
		process = new QProcess(QCoreApplication::instance());
		const auto weak = this->weak;
		QObject::connect(process, &QProcess::finished, [weak, archive, extractDir] {
			if (const auto self = weak.lock()) {
				self->rapidExtracted(archive, extractDir);
			}
		});
		QObject::connect(process, &QProcess::errorOccurred, [weak] {
			if (const auto self = weak.lock()) {
				self->finish(false);
			}
		});
		process->start(remover, {
			u"x"_q,
			u"-y"_q,
			u"-o"_q + extractDir,
			archive,
		});
	}

	void rapidExtracted(const QString &archive, const QString &extractDir) {
		if (process) {
			process->deleteLater();
			process = nullptr;
		}
		if (cancelled) {
			return;
		}
		// The archive has several builds of RapidOcrOnnx.exe (x86, x64,
		// GPU) and directory iteration order is unspecified: take the 64-bit
		// CPU one, the same that tools/prepare_ocr.py packages.
		auto source = QString();
		auto fallback = QString();
		auto iterator = QDirIterator(
			extractDir,
			QDir::Files,
			QDirIterator::Subdirectories);
		while (iterator.hasNext()) {
			const auto path = iterator.next();
			if (QFileInfo(path).fileName().compare(u"RapidOcrOnnx.exe"_q, Qt::CaseInsensitive) != 0) {
				continue;
			}
			const auto normalized = QDir::fromNativeSeparators(path);
			if (normalized.contains(u"/win-BIN-CPU-x64/"_q, Qt::CaseInsensitive)) {
				source = path;
				break;
			} else if (fallback.isEmpty()
				&& normalized.contains(u"x64"_q, Qt::CaseInsensitive)
				&& !normalized.contains(u"GPU"_q, Qt::CaseInsensitive)) {
				fallback = path;
			}
		}
		if (source.isEmpty()) {
			source = fallback;
		}
		const auto target = TargetPath(u"RapidOcrOnnx.exe"_q);
		QDir().mkpath(QFileInfo(target).absolutePath());
		QFile::remove(target);
		if (source.isEmpty() || !QFile::copy(source, target)) {
			finish(false);
			return;
		}
		QFile::remove(archive);
		advance();
	}

	void advance() {
		++index;
		downloadNext();
	}

	void paintProgress(QPainter &p, int width, int height) {
		auto hq = PainterHighQualityEnabler(p);
		const auto radius = height / 2.;
		p.setPen(Qt::NoPen);
		p.setBrush(st::windowBgOver);
		p.drawRoundedRect(QRectF(0, 0, width, height), radius, radius);
		if (total <= 0) {
			return;
		}
		const auto percent = std::clamp(double(done) / double(total), 0., 1.);
		const auto filled = int(width * percent);
		if (filled <= 0) {
			return;
		}
		p.setBrush(st::windowActiveTextFg);
		p.drawRoundedRect(QRectF(0, 0, filled, height), radius, radius);
	}
};

[[nodiscard]] std::shared_ptr<InstallerState> CreateState(
		Fn<void(bool)> done) {
	auto state = std::make_shared<InstallerState>(std::move(done));
	state->weak = state;
	return state;
}

} // namespace

bool AssetsInstalled() {
	return RuntimeInstalled();
}

void ShowAssetsBox(
		not_null<Window::SessionController*> controller,
		Fn<void(bool)> done) {
	if (AssetsInstalled()) {
		if (done) {
			done(true);
			return;
		}
		controller->show(Box([=](not_null<Ui::GenericBox*> box) {
			box->setWidth(st::boxWideWidth);
			box->setTitle(tr::lng_oxd_ocr_assets_title());
			box->addTopButton(st::boxTitleClose, [=] { box->closeBox(); });
			box->addRow(object_ptr<Ui::FlatLabel>(
				box,
				tr::lng_oxd_ocr_assets_installed(),
				st::boxLabel));
			box->addButton(tr::lng_close(), [=] { box->closeBox(); });
		}));
		return;
	}
	const auto state = CreateState(std::move(done));
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		state->box = box;
		box->setWidth(st::boxWideWidth);
		box->setTitle(tr::lng_oxd_ocr_assets_title());
		box->addTopButton(st::boxTitleClose, [=] {
			state->cancel();
			box->closeBox();
		});
		box->boxClosing() | rpl::on_next([=] {
			if (!state->finished) {
				state->cancel();
			}
		}, box->lifetime());

		const auto content = box->verticalLayout();
		state->status = content->add(
			object_ptr<Ui::FlatLabel>(
				content,
				rpl::single(QString()),
				st::boxLabel),
			style::margins(16, 4, 16, 3));
		state->count = content->add(
			object_ptr<Ui::FlatLabel>(
				content,
				rpl::single(QString()),
				st::exteraSubtitle),
			style::margins(16, 0, 16, 5));
		state->progress = content->add(
			object_ptr<Ui::RpWidget>(content),
			style::margins(16, 2, 16, 5));
		state->progress->setFixedHeight(6);
		const auto weak = state->weak;
		const auto progress = state->progress;
		progress->paintRequest() | rpl::on_next([weak, progress] {
			auto p = QPainter(progress);
			if (const auto self = weak.lock()) {
				self->paintProgress(p, progress->width(), progress->height());
			}
		}, progress->lifetime());
		state->speed = content->add(
			object_ptr<Ui::FlatLabel>(
				content,
				rpl::single(QString()),
				st::exteraSubtitle),
			style::margins(16, 0, 16, 8));

		state->start();
		box->addButton(tr::lng_cancel(), [=] {
			state->cancel();
			box->closeBox();
		});
	}));
}

} // namespace Extera::Ocr
