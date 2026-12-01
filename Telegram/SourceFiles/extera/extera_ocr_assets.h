#pragma once

#include "base/basic_types.h"

namespace Window {
class SessionController;
} // namespace Window

namespace Extera::Ocr {

// True when the Windows OCR runtime (binary + models) is present next to the
// client. Components are fetched on demand instead of being bundled.
[[nodiscard]] bool AssetsInstalled();

// Shows the component download/status box. When the assets are already
// installed it only reports the state; otherwise it downloads every component
// with a per-component progress, speed and remaining-time display.
// `done` is called once with the final result when the box was used to install.
void ShowAssetsBox(
	not_null<Window::SessionController*> controller,
	Fn<void(bool)> done = nullptr);

} // namespace Extera::Ocr
