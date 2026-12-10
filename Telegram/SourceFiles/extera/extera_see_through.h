#pragma once

#include "base/basic_types.h"
#include "extera/extera_config.h"
#include "ui/style/style_core.h"
#include "ui/image/image_prepare.h"
#include "ui/painter.h"

#include <QtGui/QImage>
#include <QtGui/QPainter>
#include <QtWidgets/QWidget>

namespace Extera {

// MD3 "Glow and Translucency": the chat bars (header, pinned / bot bars,
// composer) float over the chat and the messages scrolled under them show
// through, blurred, as in the mobile exteraGram.
[[nodiscard]] inline bool SeeThroughBars() {
	return Bool(u"material_design"_q)
		&& Bool(u"ox_md3_chats"_q, true)
		&& Bool(u"ox_md3_glow"_q, true);
}

// Paints the `source` part of `list` (in its own coordinates) blurred into
// `target` of the painter's device. The list is rendered into an image, not
// through the active painter, so it is safe inside a paintEvent.
inline void PaintSeeThroughBand(
		QPainter &p,
		not_null<QWidget*> list,
		QRect target,
		QRect source) {
	if (target.isEmpty() || source.isEmpty()) {
		return;
	}
	// The band is blurred anyway: render and blur it at a quarter of its
	// size and scale it back up. That is 16x fewer pixels to paint and blur
	// on every scroll frame (x4 more on HiDPI), with no visible difference.
	constexpr auto kDown = 4;
	const auto small = QSize(
		std::max((target.width() + kDown - 1) / kDown, 1),
		std::max((target.height() + kDown - 1) / kDown, 1));
	auto image = QImage(small, QImage::Format_ARGB32_Premultiplied);
	image.fill(Qt::transparent);
	{
		auto q = QPainter(&image);
		q.scale(1. / kDown, 1. / kDown);
		list->render(&q, QPoint(), QRegion(source), QWidget::DrawChildren);
	}
	image = Images::BlurLargeImage(
		std::move(image),
		std::max(style::ConvertScale(6) / kDown, 1));
	auto hq = PainterHighQualityEnabler(p);
	p.drawImage(QRect(target.topLeft(), target.size()), image);
}

// Paints the parts of `list` scrolled above and below `viewport` (the scroll
// area geometry in the painter's coordinates) into the bands around it.
inline void PaintSeeThroughBands(
		QPainter &p,
		not_null<QWidget*> list,
		QRect viewport,
		int scrollTop,
		int width,
		int height,
		QRect clip) {
	const auto band = [&](QRect target) {
		target = target.intersected(clip);
		PaintSeeThroughBand(
			p,
			list,
			target,
			target.translated(-viewport.x(), scrollTop - viewport.y()));
	};
	band(QRect(0, 0, width, viewport.y()));
	band(QRect(
		0,
		viewport.y() + viewport.height(),
		width,
		height - viewport.y() - viewport.height()));
}

} // namespace Extera
