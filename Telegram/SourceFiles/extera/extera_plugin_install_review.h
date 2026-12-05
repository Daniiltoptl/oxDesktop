#pragma once

#include <QtCore/QString>

namespace Window {
class SessionController;
} // namespace Window

namespace Extera::Plugins {

void ShowPluginInstallReview(
	not_null<Window::SessionController*> controller,
	const QString &path,
	bool trusted);

} // namespace Extera::Plugins
