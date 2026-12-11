#pragma once

#include "base/basic_types.h"
#include "ui/layers/generic_box.h"
#include "ui/widgets/buttons.h"
#include "styles/style_layers.h"

#include <QtCore/QPointer>

#include <algorithm>
#include <vector>

namespace Extera {

// Width the bottom row of `buttons` needs in a box of style `st`.
[[nodiscard]] inline int BoxButtonsWidth(
		const std::vector<QPointer<Ui::RoundButton>> &buttons,
		const style::Box &st = st::defaultBox) {
	auto result = st.buttonPadding.left() + st.buttonPadding.right();
	for (const auto &button : buttons) {
		if (button) {
			result += button->width() + st.buttonPadding.left();
		}
	}
	return result;
}

// Plugin dialogs are often wider than the default 320px box: long button
// texts used to run past the left edge and out of sight. Widen the box so
// the bottom row fits, up to `maxWidth`. Returns false when it still does
// not fit, so the caller can stack the buttons instead.
inline bool FitBoxToButtons(
		not_null<Ui::GenericBox*> box,
		const std::vector<QPointer<Ui::RoundButton>> &buttons,
		int maxWidth,
		const style::Box &st = st::defaultBox) {
	const auto needed = BoxButtonsWidth(buttons, st);
	box->setWidth(std::clamp(needed, st::boxWideWidth, maxWidth));
	return needed <= maxWidth;
}

} // namespace Extera
