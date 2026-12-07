/*
This file is part of Telegram Desktop,
the official desktop application for the Telegram messaging service.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "media/view/media_view_overlay_widget.h"

#include "ui/widgets/rp_window.h"

#include <QtGui/QWindow>

namespace Media::View {

void OverlayWidget::destroyProtectedWindow() {
	// Leaving the top level makes Qt drop the protected frame's texture.
	_widget->setParent(nullptr);
	_widget->setParent(_body);
	_widget->lower();
	_titleBugWorkaround->lower();
	window()->destroy();
}

void OverlayWidget::replaceProtectedWindow() {
	if (!_retireProtectedWindow) {
		return;
	}
	destroyProtectedWindow();
	_retireProtectedWindow = false;
	_widget->show();
	displayFinished(anim::activation::normal);
}

} // namespace Media::View
