#include "extera/extera_plugin_install_review.h"

#include "extera/extera_config.h"
#include "extera/extera_plugins.h"
#include "extera/extera_plugins_ui.h"
#include "window/window_session_controller.h"

namespace Extera::Plugins {

void ShowPluginInstallReview(
	not_null<Window::SessionController*> controller,
	const QString &path,
	bool trusted) {
	// Turning "Unknown sources" on already takes the 30-second
	// acknowledgement, and that choice is saved. Asking for it again on every
	// install made the setting look like it did not stick. The install box
	// still marks an unverified package and only it can call install().
	ShowInstallBox(controller, path, trusted);
}

} // namespace Extera::Plugins
