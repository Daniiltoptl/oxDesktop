#pragma once

#include <QtCore/QString>

namespace Extera::CrashHandler {

// Release builds are made without Breakpad, so a native crash used to
// leave nothing behind but the "working" marker. On Windows this installs
// an unhandled-exception filter that writes tdata/last_crash.txt (exception,
// faulting module + offset, call stack as module + offset) and a minidump
// into tdata/dumps. Elsewhere it does nothing.
void Install(const QString &workingDir);

// The summary written by the previous crash, or an empty string. The file
// is renamed to last_crash_shown.txt so it is reported only once and stays
// available for a bug report.
[[nodiscard]] QString TakeLastCrashSummary(const QString &workingDir);

} // namespace Extera::CrashHandler
