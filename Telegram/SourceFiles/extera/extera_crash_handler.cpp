#include "extera/extera_crash_handler.h"

#include <QtCore/QDir>
#include <QtCore/QFile>
#include <QtCore/QFileInfo>

#ifdef Q_OS_WIN
#include <windows.h>
#include <dbghelp.h>
#include <cstdarg>
#include <cstdio>
#include <cwchar>

#pragma comment(lib, "dbghelp.lib")
#endif // Q_OS_WIN

namespace Extera::CrashHandler {
namespace {

#ifdef Q_OS_WIN

wchar_t SummaryPath[MAX_PATH] = { 0 };
wchar_t DumpsPath[MAX_PATH] = { 0 };
LPTOP_LEVEL_EXCEPTION_FILTER Previous = nullptr;
volatile LONG Handling = 0;

// Everything below runs inside a crashed process: no heap, no Qt, only
// fixed buffers and plain Win32 calls.
struct Buffer {
	char data[16 * 1024] = { 0 };
	int size = 0;

	void append(const char *format, ...) {
		if (size >= int(sizeof(data)) - 1) {
			return;
		}
		va_list args;
		va_start(args, format);
		const auto written = _vsnprintf_s(
			data + size,
			sizeof(data) - size,
			_TRUNCATE,
			format,
			args);
		va_end(args);
		size = (written < 0) ? int(sizeof(data)) - 1 : (size + written);
	}
};

Buffer CrashText;

void AppendModuleOffset(Buffer &buffer, const void *address) {
	auto module = HMODULE(nullptr);
	const auto found = GetModuleHandleExW(
		GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS
			| GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
		reinterpret_cast<LPCWSTR>(address),
		&module);
	if (!found || !module) {
		buffer.append("0x%p", address);
		return;
	}
	wchar_t path[MAX_PATH] = { 0 };
	GetModuleFileNameW(module, path, MAX_PATH);
	const wchar_t *name = path;
	for (auto i = path; *i; ++i) {
		if (*i == L'\\' || *i == L'/') {
			name = i + 1;
		}
	}
	char utf8[MAX_PATH * 3] = { 0 };
	WideCharToMultiByte(CP_UTF8, 0, name, -1, utf8, sizeof(utf8), nullptr, nullptr);
	buffer.append(
		"%s+0x%llx",
		utf8,
		static_cast<unsigned long long>(
			reinterpret_cast<const char*>(address)
				- reinterpret_cast<const char*>(module)));
}

void WriteSummary() {
	const auto file = CreateFileW(
		SummaryPath,
		GENERIC_WRITE,
		0,
		nullptr,
		CREATE_ALWAYS,
		FILE_ATTRIBUTE_NORMAL,
		nullptr);
	if (file == INVALID_HANDLE_VALUE) {
		return;
	}
	auto written = DWORD(0);
	WriteFile(file, CrashText.data, DWORD(CrashText.size), &written, nullptr);
	CloseHandle(file);
}

void WriteMinidump(EXCEPTION_POINTERS *info) {
	if (!DumpsPath[0]) {
		return;
	}
	SYSTEMTIME now;
	GetLocalTime(&now);
	wchar_t path[MAX_PATH] = { 0 };
	_snwprintf_s(
		path,
		MAX_PATH,
		_TRUNCATE,
		L"%soxdesktop-%04d%02d%02d-%02d%02d%02d.dmp",
		DumpsPath,
		now.wYear,
		now.wMonth,
		now.wDay,
		now.wHour,
		now.wMinute,
		now.wSecond);
	const auto file = CreateFileW(
		path,
		GENERIC_WRITE,
		0,
		nullptr,
		CREATE_ALWAYS,
		FILE_ATTRIBUTE_NORMAL,
		nullptr);
	if (file == INVALID_HANDLE_VALUE) {
		return;
	}
	auto exception = MINIDUMP_EXCEPTION_INFORMATION();
	exception.ThreadId = GetCurrentThreadId();
	exception.ExceptionPointers = info;
	exception.ClientPointers = FALSE;
	MiniDumpWriteDump(
		GetCurrentProcess(),
		GetCurrentProcessId(),
		file,
		MINIDUMP_TYPE(MiniDumpNormal | MiniDumpWithThreadInfo),
		&exception,
		nullptr,
		nullptr);
	CloseHandle(file);
	char utf8[MAX_PATH * 3] = { 0 };
	WideCharToMultiByte(CP_UTF8, 0, path, -1, utf8, sizeof(utf8), nullptr, nullptr);
	CrashText.append("minidump: %s\r\n", utf8);
}

LONG WINAPI Filter(EXCEPTION_POINTERS *info) {
	if (InterlockedExchange(&Handling, 1) != 0) {
		return EXCEPTION_CONTINUE_SEARCH;
	}
	const auto record = info ? info->ExceptionRecord : nullptr;
	if (record) {
		CrashText.append(
			"exception 0x%08lX at ",
			static_cast<unsigned long>(record->ExceptionCode));
		AppendModuleOffset(CrashText, record->ExceptionAddress);
		if (record->ExceptionCode == EXCEPTION_ACCESS_VIOLATION
			&& record->NumberParameters >= 2) {
			const auto kind = record->ExceptionInformation[0];
			CrashText.append(
				" (%s 0x%llx)",
				(kind == 0) ? "read" : (kind == 1) ? "write" : "execute",
				static_cast<unsigned long long>(
					record->ExceptionInformation[1]));
		}
		CrashText.append("\r\n");
	}
	CrashText.append("thread %lu\r\nstack:\r\n", GetCurrentThreadId());
	void *frames[64] = { nullptr };
	const auto count = RtlCaptureStackBackTrace(0, 64, frames, nullptr);
	for (auto i = 0; i != int(count); ++i) {
		CrashText.append("  #%02d ", i);
		AppendModuleOffset(CrashText, frames[i]);
		CrashText.append("\r\n");
	}
	WriteSummary();
	WriteMinidump(info);
	WriteSummary();
	return Previous ? Previous(info) : EXCEPTION_CONTINUE_SEARCH;
}

#endif // Q_OS_WIN

} // namespace

void Install(const QString &workingDir) {
#ifdef Q_OS_WIN
	const auto tdata = QDir(workingDir).filePath(QStringLiteral("tdata"));
	QDir().mkpath(tdata + QStringLiteral("/dumps"));
	const auto summary = QDir::toNativeSeparators(
		tdata + QStringLiteral("/last_crash.txt")).toStdWString();
	const auto dumps = QDir::toNativeSeparators(
		tdata + QStringLiteral("/dumps/")).toStdWString();
	if (summary.size() >= MAX_PATH || dumps.size() >= MAX_PATH - 40) {
		return;
	}
	wcsncpy_s(SummaryPath, summary.c_str(), _TRUNCATE);
	wcsncpy_s(DumpsPath, dumps.c_str(), _TRUNCATE);
	Previous = SetUnhandledExceptionFilter(Filter);
#else // Q_OS_WIN
	Q_UNUSED(workingDir);
#endif // Q_OS_WIN
}

QString TakeLastCrashSummary(const QString &workingDir) {
	const auto tdata = QDir(workingDir).filePath(QStringLiteral("tdata"));
	const auto path = tdata + QStringLiteral("/last_crash.txt");
	auto file = QFile(path);
	if (!file.open(QIODevice::ReadOnly)) {
		return QString();
	}
	const auto result = QString::fromUtf8(file.read(16 * 1024)).trimmed();
	file.close();
	const auto shown = tdata + QStringLiteral("/last_crash_shown.txt");
	QFile::remove(shown);
	QFile::rename(path, shown);
	return result;
}

} // namespace Extera::CrashHandler
