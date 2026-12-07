/*
This file is part of Telegram Desktop,
the official desktop application for the Telegram messaging service.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "ui/chat/pinned_bar.h"

#include "extera/extera_config.h"

#include "styles/palette.h"
#include "ui/chat/message_bar.h"
#include "ui/effects/spoiler_mess.h"
#include "ui/widgets/buttons.h"
#include "ui/widgets/shadow.h"
#include "ui/wrap/fade_wrap.h"

#include "styles/style_chat_helpers.h"

#include <QtGui/QtEvents>
#include <QtGui/QLinearGradient>
#include <QtGui/QPainterPath>

namespace Ui {

PinnedBar::PinnedBar(
	not_null<QWidget*> parent,
	Fn<bool()> customEmojiPaused,
rpl::producer<> customEmojiPausedChanges,
BackdropPainter backdrop)
: _wrap(parent, object_ptr<RpWidget>(parent))
, _shadow(std::make_unique<PlainShadow>(_wrap.parentWidget()))
, _customEmojiPaused(std::move(customEmojiPaused)) {
	const auto paintBackdrop = std::move(backdrop);
	// The legacy branch fills the complete row explicitly; keeping parent
	// background erasure off is safe there and allows MD3 glass to show through
	// before the first paint callback runs.
	_wrap.setAttribute(Qt::WA_OpaquePaintEvent, false);
	_wrap.setAttribute(Qt::WA_NoSystemBackground, true);
	_wrap.entity()->setAttribute(Qt::WA_OpaquePaintEvent, false);
	_wrap.entity()->setAttribute(Qt::WA_NoSystemBackground, true);
	_wrap.hide(anim::type::instant);
	_shadow->hide();

	_shadow->showOn(rpl::combine(
		_wrap.shownValue(),
		_wrap.heightValue(),
		rpl::mappers::_1 && rpl::mappers::_2 > 0
	) | rpl::filter([=](bool shown) {
		return (shown == _shadow->isHidden());
	}));

	_wrap.entity()->paintRequest(
	) | rpl::on_next([=](QRect clip) {
		auto p = QPainter(_wrap.entity());
		const auto material = Extera::Bool(u"material_design"_q)
			&& Extera::Bool(u"ox_md3_chats"_q, true);
		if (!material) {
			p.fillRect(clip, st::historyPinnedBg);
			return;
		}

		const auto surface = QRectF(_wrap.entity()->rect()).adjusted(
			style::ConvertScale(8),
			style::ConvertScale(3),
			-style::ConvertScale(8),
			-style::ConvertScale(3));
		if (surface.width() <= 0. || surface.height() <= 0.) {
			return;
		}
		const auto radius = std::min(
			surface.height() / 2.,
			double(style::ConvertScale(16)));
		p.setRenderHint(QPainter::Antialiasing);
		if (paintBackdrop) {
			p.save();
			QPainterPath clip;
			clip.addRoundedRect(surface, radius, radius);
			p.setClipPath(clip);
			paintBackdrop(p, _wrap.entity(), surface.toAlignedRect());
			p.restore();
		}
		p.setPen(Qt::NoPen);
		p.setBrush(QColor(0, 0, 0, 12));
		p.drawRoundedRect(
			surface.translated(0., style::ConvertScale(2)),
			radius + 1.,
			radius + 1.);
		// Keep the row below composited through the glass surface. A blurred
		// wallpaper snapshot first gives the translucent surface its chat context.
		auto fill = st::historyPinnedBg->c;
		fill.setAlpha(174);
		p.setBrush(fill);
		p.drawRoundedRect(surface, radius, radius);

		auto highlight = st::windowBgActive->c;
		highlight.setAlpha(18);
		auto wash = QLinearGradient(surface.topLeft(), surface.bottomLeft());
		wash.setColorAt(0., highlight);
		highlight.setAlpha(0);
		wash.setColorAt(1., highlight);
		p.setBrush(wash);
		p.drawRoundedRect(
			surface.adjusted(1., 1., -1., -1.),
			std::max(0., radius - 1.),
			std::max(0., radius - 1.));

		auto outline = st::windowBgActive->c;
		outline.setAlpha(52);
		p.setBrush(Qt::NoBrush);
		p.setPen(QPen(outline, 1.));
		p.drawRoundedRect(surface, radius, radius);
	}, lifetime());
	if (customEmojiPausedChanges) {
		std::move(
			customEmojiPausedChanges
		) | rpl::on_next([=] {
			_wrap.entity()->update();
		}, lifetime());
	}
}

PinnedBar::~PinnedBar() {
	_right.button.destroy();
}

void PinnedBar::setContent(rpl::producer<Ui::MessageBarContent> content) {
	_contentLifetime.destroy();

	auto copy = std::move(
		content
	) | rpl::start_spawning(_contentLifetime);

	rpl::duplicate(
		copy
	) | rpl::filter([=](const MessageBarContent &content) {
		return !content.title.isEmpty() || !content.text.text.isEmpty();
	}) | rpl::on_next([=](MessageBarContent &&content) {
		const auto creating = !_bar;
		if (creating) {
			createControls();
		}

		// In most cases the new right button should arrive
		// before we want to get its width.
		const auto right = _right.button ? _right.button->width() : 0;
		content.margins = { 0, 0, right, 0 };

		_bar->set(std::move(content));
		if (creating) {
			_bar->finishAnimating();
		}
	}, _contentLifetime);

	std::move(
		copy
	) | rpl::map([=](const MessageBarContent &content) {
		return content.title.isEmpty() || content.text.text.isEmpty();
	}) | rpl::on_next_done([=](bool hidden) {
		_shouldBeShown = !hidden;
		if (!_forceHidden) {
			_wrap.toggle(_shouldBeShown, anim::type::normal);
		} else if (!_shouldBeShown) {
			_bar = nullptr;
		}
	}, [=] {
		_forceHidden = true;
		_wrap.toggle(false, anim::type::normal);
	}, _contentLifetime);
}

void PinnedBar::setRightButton(object_ptr<Ui::RpWidget> button) {
	const auto hasPrevious = (_right.button != nullptr);
	if (auto previous = _right.button.release()) {
		using Unique = base::unique_qptr<Ui::FadeWrapScaled<Ui::RpWidget>>;
		_right.previousButtonLifetime = previous->shownValue(
		) | rpl::filter(!rpl::mappers::_1) | rpl::on_next([=] {
			_right.previousButtonLifetime.destroy();
		});
		previous->hide(anim::type::normal);
		_right.previousButtonLifetime.make_state<Unique>(Unique{ previous });
	}
	_right.button.create(_wrap.entity(), std::move(button));
	if (_right.button) {
		_right.button->setParent(_wrap.entity());
		if (hasPrevious) {
			_right.button->setDuration(st::defaultMessageBar.duration);
			_right.button->show(anim::type::normal);
		} else {
			_right.button->setDuration(0);
			_right.button->show(anim::type::instant);
		}

		// The button is created and replaced deeper in the tree than the bars
		// container watches, so it wouldn't be placed in the visual Tab order.
		RefreshVisualTabOrder(_right.button.data());
	}
	if (_bar) {
		updateControlsGeometry(_wrap.geometry());
	}
}

void PinnedBar::updateControlsGeometry(QRect wrapGeometry) {
	_bar->widget()->resizeToWidth(wrapGeometry.width());
	if (_right.button) {
		_right.button->moveToRight(0, 0);
	}
}

void PinnedBar::setShadowGeometryPostprocess(Fn<QRect(QRect)> postprocess) {
	_shadowGeometryPostprocess = std::move(postprocess);
	updateShadowGeometry(_wrap.geometry());
}

void PinnedBar::updateShadowGeometry(QRect wrapGeometry) {
	const auto regular = QRect(
		wrapGeometry.x(),
		wrapGeometry.y() + wrapGeometry.height(),
		wrapGeometry.width(),
		st::lineWidth);
	_shadow->setGeometry(_shadowGeometryPostprocess
		? _shadowGeometryPostprocess(regular)
		: regular);
}

void PinnedBar::createControls() {
	Expects(!_bar);

	_bar = std::make_unique<MessageBar>(
		_wrap.entity(),
		st::defaultMessageBar,
		_customEmojiPaused);
	if (_right.button) {
		_right.button->raise();
	}

	// Clicks.
	_bar->widget()->setCursor(style::cur_pointer);
	const auto fillClicks = [=](
			Qt::MouseButton button,
			rpl::event_stream<> &stream) {
		_bar->widget()->events(
		) | rpl::filter([=](not_null<QEvent*> event) {
			return (event->type() == QEvent::MouseButtonPress)
				&& (static_cast<QMouseEvent*>(event.get())->button()
						== button);
		}) | rpl::map([=] {
			return _bar->widget()->events(
			) | rpl::filter([](not_null<QEvent*> event) {
				return (event->type() == QEvent::MouseButtonRelease);
			}) | rpl::take(1) | rpl::filter([=](not_null<QEvent*> event) {
				return _bar->widget()->rect().contains(
					static_cast<QMouseEvent*>(event.get())->pos());
			});
		}) | rpl::flatten_latest(
		) | rpl::to_empty | rpl::start_to_stream(
			stream,
			_bar->widget()->lifetime());
	};
	fillClicks(Qt::LeftButton, _barClicks);
	fillClicks(Qt::RightButton, _barRightClicks);

	_bar->widget()->move(0, 0);
	_bar->widget()->show();
	_wrap.entity()->resize(
		_wrap.entity()->width(),
		_bar->widget()->height());

	_wrap.geometryValue(
	) | rpl::on_next([=](QRect rect) {
		updateShadowGeometry(rect);
		updateControlsGeometry(rect);
	}, _bar->widget()->lifetime());

	_wrap.shownValue(
	) | rpl::skip(
		1
	) | rpl::filter([=](bool shown) {
		return !shown && !_forceHidden;
	}) | rpl::on_next([=] {
		_bar = nullptr;
	}, _bar->widget()->lifetime());

	Ensures(_bar != nullptr);
}

void PinnedBar::show() {
	if (!_forceHidden) {
		return;
	}
	_forceHidden = false;
	if (_shouldBeShown) {
		_wrap.show(anim::type::instant);
	} else if (!_wrap.isHidden() && !_wrap.animating()) {
		_wrap.hide(anim::type::instant);
	}
}

void PinnedBar::hide() {
	if (_forceHidden) {
		return;
	}
	_forceHidden = true;
	_wrap.hide(anim::type::instant);
}

void PinnedBar::raise() {
	_wrap.raise();
	_shadow->raise();
}

void PinnedBar::customEmojiRepaint() {
	if (_bar) {
		_bar->customEmojiRepaint();
	}
}

void PinnedBar::finishAnimating() {
	_wrap.finishAnimating();
}

void PinnedBar::move(int x, int y) {
	_wrap.move(x, y);
}

void PinnedBar::resizeToWidth(int width) {
	_wrap.entity()->resizeToWidth(width);
	if (!_wrap.width()) {
		_wrap.resizeToWidth(width);
	}
}

int PinnedBar::height() const {
	return !_forceHidden
		? _wrap.height()
		: _shouldBeShown
		? st::historyReplyHeight
		: 0;
}

rpl::producer<int> PinnedBar::heightValue() const {
	return _wrap.heightValue();
}

rpl::producer<> PinnedBar::barClicks() const {
	return _barClicks.events();
}

rpl::producer<> PinnedBar::barRightClicks() const {
	return _barRightClicks.events();
}

rpl::producer<> PinnedBar::contextMenuRequested() const {
	return _wrap.entity()->paintRequest(
	) | rpl::filter([=] {
		return _bar && _bar->widget();
	}) | rpl::map([=] {
		return _bar->widget()->events(
		) | rpl::filter([](not_null<QEvent*> event) {
			return (event->type() == QEvent::ContextMenu);
		}) | rpl::to_empty;
	}) | rpl::flatten_latest();
}

} // namespace Ui
