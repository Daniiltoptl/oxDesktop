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
	const auto metadata = Call(u"metadata"_q, QJsonObject{
		{ u"path"_q, path },
	}).toObject();
	if (metadata.isEmpty()) {
		ShowInstallBox(controller, path, trusted);
		return;
	}
	const auto hashTrusted = Call(u"is_trusted"_q, QJsonObject{
		{ u"path"_q, path },
	}).toBool();
	if (trusted || hashTrusted || !Bool(u"plugins_unknown_sources"_q)) {
		ShowInstallBox(controller, path, trusted);
		return;
	}

	// Unknown packages must pass an explicit security acknowledgement before
	// opening the package-specific review and install screen. That review remains
	// the only place that can call install().
	ShowUnknownSourcesWarning(controller, [=](bool accepted) {
		if (accepted) {
			ShowInstallBox(controller, path, false);
		}
	});
}

} // namespace Extera::Plugins
