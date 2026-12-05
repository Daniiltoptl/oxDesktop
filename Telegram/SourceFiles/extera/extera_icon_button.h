#pragma once

#include "extera/extera_icon_pack.h"
#include "ui/painter.h"
#include "ui/widgets/buttons.h"

#include <QtGui/QtEvents>

namespace Extera {

// App-local IconButton extension. Keeping this in SourceFiles lets icon packs
// work without changing the upstream lib_ui submodule.
class IconPackButton : public Ui::IconButton {
public:
	using Ui::IconButton::IconButton;

	void setIconPainter(Fn<bool(QPainter &, QRect, QColor)> painter) {
		_iconPainter = std::move(painter);
		IconPacks::Changes() | rpl::on_next([=] {
			update();
		}, lifetime());
		update();
	}

	void setPackIcon(Fn<QString()> resourceName) {
		setIconPainter([resourceName = std::move(resourceName)](
				QPainter &painter,
				QRect rect,
				QColor) {
			return IconPacks::Paint(painter, resourceName(), rect);
		});
	}

protected:
	void paintEvent(QPaintEvent *event) override {
		if (!_iconPainter) {
			Ui::IconButton::paintEvent(event);
			return;
		}
		const auto &style = st();
		const auto &icon = style.icon;
		auto position = style.iconPosition;
		if (position.x() < 0) {
			position.setX((width() - icon.width()) / 2);
		}
		if (position.y() < 0) {
			position.setY((height() - icon.height()) / 2);
		}
		const auto target = QRect(
			position,
			QSize(icon.width(), icon.height()));
		const auto dpr = devicePixelRatioF();
		auto image = QImage(
			QSize(
				qMax(1, qRound(target.width() * dpr)),
				qMax(1, qRound(target.height() * dpr))),
			QImage::Format_ARGB32_Premultiplied);
		image.setDevicePixelRatio(dpr);
		image.fill(Qt::transparent);
		auto overridePainter = QPainter(&image);
		const auto painted = _iconPainter(
				overridePainter,
				QRect(QPoint(), target.size()),
				QColor());
		overridePainter.end();
		if (!painted) {
			Ui::IconButton::paintEvent(event);
			return;
		}
		Painter painter(this);
		paintRipple(painter, style.rippleAreaPosition);
		painter.drawImage(target, image);
	}

private:
	Fn<bool(QPainter &, QRect, QColor)> _iconPainter;

};

inline void SetIconPainter(
		Ui::IconButton *button,
		Fn<bool(QPainter &, QRect, QColor)> painter) {
	if (const auto packButton = dynamic_cast<IconPackButton*>(button)) {
		packButton->setIconPainter(std::move(painter));
	}
}

inline void SetPackIcon(
		Ui::IconButton *button,
		Fn<QString()> resourceName) {
	if (const auto packButton = dynamic_cast<IconPackButton*>(button)) {
		packButton->setPackIcon(std::move(resourceName));
	}
}

inline void SetPackIcon(Ui::IconButton *button, QString resourceName) {
	SetPackIcon(button, [resourceName = std::move(resourceName)] {
		return resourceName;
	});
}

} // namespace Extera
