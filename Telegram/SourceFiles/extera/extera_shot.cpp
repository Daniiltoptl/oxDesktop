#include "extera/extera_shot.h"

#include "history/history_item.h"
#include "history/history.h"
#include "history/history_item_components.h"
#include "history/view/history_view_element.h"
#include "data/data_forum.h"
#include "window/window_session_controller.h"
#include "data/data_peer.h"
#include "ui/userpic_view.h"
#include "ui/chat/chat_style.h"
#include "ui/chat/chat_theme.h"
#include "ui/effects/path_shift_gradient.h"
#include "ui/painter.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "styles/style_basic.h"
#include "styles/style_chat.h"

#include <QtCore/QBuffer>
#include <QtCore/QMimeData>
#include <QtGui/QClipboard>
#include <QtGui/QGuiApplication>
#include <QtGui/QPainter>
#include <QtGui/QLinearGradient>
#include <cmath>
#include <algorithm>
#include <memory>
#include <vector>

namespace Extera {
namespace {

struct RenderedMessage {
	HistoryItem *item = nullptr;
	std::unique_ptr<HistoryView::Element> view;
};

class MessageShotDelegate final : public HistoryView::DefaultElementDelegate {
public:
	MessageShotDelegate(
		not_null<Window::SessionController*> controller,
		not_null<History*> history)
	: _history(history)
	, _pathGradient(HistoryView::MakePathShiftGradient(
		controller->chatStyle(),
		[] {})) {
	}

	bool elementAnimationsPaused() override {
		return true;
	}

	not_null<Ui::PathShiftGradient*> elementPathShiftGradient() override {
		return _pathGradient.get();
	}

	HistoryView::Context elementContext() override {
		return HistoryView::Context::AdminLog;
	}

	bool elementHideReply(
			not_null<const HistoryView::Element*> view) override {
		if (const auto reply = view->data()->Get<HistoryMessageReply>()) {
			const auto peerId = reply->externalPeerId()
				? reply->externalPeerId()
				: _history->peer->id;
			if (reply->fields().manualQuote) {
				return false;
			} else if (peerId == _history->peer->id) {
				return _history->asForum()
					&& _history->asForum()->topicFor(reply->messageId());
			}
		}
		return false;
	}

	HistoryView::ElementChatMode elementChatMode() override {
		return HistoryView::ElementChatMode::Wide;
	}

private:
	const not_null<History*> _history;
	const std::unique_ptr<Ui::PathShiftGradient> _pathGradient;
};

QImage CropTransparentBounds(const QImage &image, float64 ratio) {
	if (image.isNull()) {
		return {};
	}
	auto minX = image.width();
	auto minY = image.height();
	auto maxX = -1;
	auto maxY = -1;
	for (auto y = 0; y != image.height(); ++y) {
		const auto line = image.constScanLine(y);
		for (auto x = 0; x != image.width(); ++x) {
			if (qAlpha(reinterpret_cast<const QRgb*>(line)[x])) {
				minX = std::min(minX, x);
				minY = std::min(minY, y);
				maxX = std::max(maxX, x);
				maxY = std::max(maxY, y);
			}
		}
	}
	if (maxX < minX || maxY < minY) {
		return {};
	}
	const auto left = std::max(0, minX - qRound(4. * ratio));
	const auto top = std::max(0, minY - qRound(4. * ratio));
	const auto right = std::min(image.width() - 1, maxX + qRound(4. * ratio));
	const auto bottom = std::min(image.height() - 1, maxY + qRound(4. * ratio));
	auto result = image.copy(left, top, right - left + 1, bottom - top + 1);
	result.setDevicePixelRatio(ratio);
	return result;
}

} // namespace

void TakeMessagesShot(
		Window::SessionController *controller,
		const std::vector<HistoryItem*> &items) {
	if (!controller || items.empty()) {
		return;
	}

	const auto ratio = style::DevicePixelRatio();
	auto validItems = std::vector<not_null<HistoryItem*>>();
	validItems.reserve(items.size());
	for (const auto item : items) {
		if (item
				&& controller->session().data().message(item->fullId()) == item
				&& (validItems.empty()
					|| item->history() == validItems.front()->history())) {
			validItems.push_back(item);
		}
	}
	auto rendered = std::vector<RenderedMessage>();
	if (!validItems.empty()) {
		auto delegate = MessageShotDelegate(
			controller,
			validItems.front()->history());
		rendered.reserve(validItems.size());
		for (const auto item : validItems) {
			rendered.push_back({ item, item->createView(&delegate) });
		}
	}

	if (rendered.empty()) {
		controller->showToast(u"Не удалось создать снимок сообщений"_q);
		return;
	}

	auto width = 430;
	for (const auto item : validItems) {
		const auto view = item->mainView();
		width = std::max(width, view ? view->width() : 0);
	}
	if (rendered.size() > 1) {
		auto current = rendered.front().view.get();
		current->setAttachToPrevious(false);
		for (auto i = 1; i != int(rendered.size()); ++i) {
			auto next = rendered[i].view.get();
			if (next->isHidden()) {
				next->setDisplayDate(false);
				continue;
			}
			next->setDisplayDate(next->dateTime().date()
				!= current->dateTime().date());
			const auto attached = next->computeIsAttachToPrevious(current);
			next->setAttachToPrevious(attached, current);
			current->setAttachToNext(attached, next);
			current = next;
		}
		current->setAttachToNext(false);
	} else {
		rendered.front().view->setAttachToPrevious(false);
		rendered.front().view->setAttachToNext(false);
	}

	auto totalContentH = 0;
	for (auto &message : rendered) {
		message.view->itemDataChanged();
		totalContentH += message.view->resizeGetHeight(width);
	}
	if (totalContentH <= 0) {
		return;
	}
	auto contentImage = QImage(
		qRound(static_cast<double>(width) * ratio),
		qRound(static_cast<double>(totalContentH) * ratio),
		QImage::Format_ARGB32_Premultiplied);
	contentImage.setDevicePixelRatio(ratio);
	contentImage.fill(Qt::transparent);
	{
		Painter p(&contentImage);
		p.setRenderHint(QPainter::Antialiasing);
		p.setRenderHint(QPainter::SmoothPixmapTransform);
		p.setRenderHint(QPainter::TextAntialiasing);
		const auto viewport = QRect(0, 0, width, totalContentH);
		const auto theme = controller->currentChatTheme();
		const auto style = controller->chatStyle();
		auto userpicView = Ui::PeerUserpicView();
		int y = 0;
		for (const auto &message : rendered) {
			const auto view = message.view.get();
			const auto rect = QRect(0, 0, width, view->height());
			auto context = theme->preparePaintContext(
				style,
				viewport,
				rect,
				rect,
				true);
			context.outbg = view->hasOutLayout();
			p.translate(0, y);
			view->draw(p, context);
			if (view->displayFromPhoto() || message.item->isPost()) {
				const auto peer = message.item->displayFrom()
					? message.item->displayFrom()
					: message.item->from().get();
				if (peer) {
					peer->paintUserpic(
						p,
						userpicView,
						st::msgMargin.left(),
						view->height() - st::msgPhotoSize,
						st::msgPhotoSize,
						true);
				}
			}
			p.translate(0, -y);
			y += view->height();
		}
	}
	contentImage = CropTransparentBounds(contentImage, ratio);
	if (contentImage.isNull()) {
		return;
	}
	const auto contentW = int(std::ceil(contentImage.width() / ratio));
	const auto contentH = int(std::ceil(contentImage.height() / ratio));

	const auto padX = 26;
	const auto padY = 22;
	const auto bottomBarH = 20;
	const auto shotW = contentW + padX * 2;
	const auto shotH = contentH + padY * 2 + bottomBarH;

	auto finalImage = QImage(
		qRound(shotW * ratio),
		qRound(shotH * ratio),
		QImage::Format_ARGB32_Premultiplied);
	finalImage.setDevicePixelRatio(ratio);
	finalImage.fill(Qt::transparent);

	{
		Painter p(&finalImage);
		p.setRenderHint(QPainter::Antialiasing);
		p.setRenderHint(QPainter::SmoothPixmapTransform);
		p.setRenderHint(QPainter::TextAntialiasing);

		const auto cardRect = QRectF(0.5, 0.5, shotW - 1, shotH - 1);
		auto grad = QLinearGradient(0, 0, shotW, shotH);
		grad.setColorAt(0.0, QColor(24, 26, 31));
		grad.setColorAt(0.5, QColor(18, 19, 23));
		grad.setColorAt(1.0, QColor(12, 13, 16));
		p.setBrush(grad);
		p.setPen(QPen(QColor(255, 255, 255, 24), 1.0));
		p.drawRoundedRect(cardRect, 14.0, 14.0);

		p.drawImage(padX, padY, contentImage);

		p.setFont(st::semiboldFont);
		p.setPen(QColor(255, 255, 255, 80));
		p.drawText(
			QRect(0, shotH - padY - 2, shotW - padX, bottomBarH),
			Qt::AlignRight | Qt::AlignVCenter,
			u"oxDesktop"_q);
	}

	auto mime = std::make_unique<QMimeData>();
	mime->setImageData(finalImage);
	QByteArray pngBytes;
	{
		QBuffer buffer(&pngBytes);
		buffer.open(QIODevice::WriteOnly);
		finalImage.save(&buffer, "PNG");
	}
	mime->setData(u"image/png"_q, pngBytes);
	mime->setData(u"PNG"_q, pngBytes);
	QGuiApplication::clipboard()->setMimeData(mime.release());

	if (rendered.size() > 1) {
		controller->showToast(tr::lng_oxd_toast_shots_copied(tr::now));
	} else {
		controller->showToast(tr::lng_oxd_toast_shot_copied(tr::now));
	}
}

void TakeMessagesShot(
		Window::SessionController *controller,
		const std::vector<not_null<HistoryItem*>> &items) {
	auto raw = std::vector<HistoryItem*>();
	raw.reserve(items.size());
	for (const auto item : items) {
		raw.push_back(item.get());
	}
	TakeMessagesShot(controller, raw);
}

void TakeMessageShot(
		Window::SessionController *controller,
		HistoryItem *item) {
	if (item) {
		TakeMessagesShot(controller, std::vector<HistoryItem*>{ item });
	}
}

} // namespace Extera
