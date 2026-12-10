#pragma once

#include "base/basic_types.h"
#include "extera/extera_config.h"
#include "ui/style/style_core.h"
#include "ui/image/image_prepare.h"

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
	const auto ratio = style::DevicePixelRatio();
	auto image = QImage(
		target.size() * ratio,
		QImage::Format_ARGB32_Premultiplied);
	image.setDevicePixelRatio(ratio);
	image.fill(Qt::transparent);
	{
		auto q = QPainter(&image);
		list->render(&q, QPoint(), QRegion(source), QWidget::DrawChildren);
	}
	image = Images::BlurLargeImage(
		std::move(image),
		style::ConvertScale(6) * ratio);
	image.setDevicePixelRatio(ratio);
	p.drawImage(target.topLeft(), image);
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
