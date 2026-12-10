#include "extera/extera_memory_trim.h"

#include "base/timer.h"
#include "core/application.h"

#include <QtGui/QPixmapCache>

#ifdef Q_OS_WIN
#include <windows.h>
#elif defined __GLIBC__
#include <malloc.h>
#endif

namespace Extera::MemoryTrim {
namespace {

constexpr auto kFirstTrimDelay = crl::time(60 * 1000);
constexpr auto kTrimInterval = crl::time(10 * 60 * 1000);

void Trim() {
	QPixmapCache::clear();
#ifdef Q_OS_WIN
	HeapCompact(GetProcessHeap(), 0);
	SetProcessWorkingSetSize(GetCurrentProcess(), SIZE_T(-1), SIZE_T(-1));
#elif defined __GLIBC__
	malloc_trim(0);
#endif
}

} // namespace

void Start() {
	static auto started = false;
	if (started) {
		return;
	}
	started = true;
	// Intentionally leaked: the process exits with them, and destroying a
	// timer after QApplication is gone is not safe.
	const auto timer = new base::Timer();
	const auto first = new bool(true);
	const auto lifetime = new rpl::lifetime();
	timer->setCallback([=] {
		Trim();
		if (*first) {
			*first = false;
			timer->callEach(kTrimInterval);
		}
	});
	Core::App().appDeactivatedValue(
	) | rpl::on_next([=](bool deactivated) {
		if (deactivated) {
			*first = true;
			timer->callOnce(kFirstTrimDelay);
		} else {
			timer->cancel();
		}
	}, *lifetime);
}

} // namespace Extera::MemoryTrim
