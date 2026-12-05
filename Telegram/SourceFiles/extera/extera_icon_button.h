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

	void setPackIcon(Fn<QString()> resourceName) {
		_resourceName = std::move(resourceName);
		IconPacks::Changes() | rpl::on_next([=] {
			update();
		}, lifetime());
		update();
	}

protected:
	void paintEvent(QPaintEvent *event) override {
		if (!_resourceName) {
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
		const auto image = IconPacks::Resolve(
			_resourceName(),
			QSize(
				qMax(1, qRound(target.width() * dpr)),
				qMax(1, qRound(target.height() * dpr))));
		if (image.isNull()) {
			Ui::IconButton::paintEvent(event);
			return;
		}
		Painter painter(this);
		paintRipple(painter, style.rippleAreaPosition);
		painter.drawImage(target, image);
	}

private:
	Fn<QString()> _resourceName;

};

} // namespace Extera
