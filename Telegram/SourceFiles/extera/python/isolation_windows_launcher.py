"""Windows AppContainer/Job launcher for the isolated plugin worker.

This module intentionally has no in-process fallback. A launch is accepted
only after private runtime staging, AppContainer token creation, restricted
IPC handle inheritance, and Job assignment all succeed.
"""

import ctypes
from ctypes import wintypes
import os
import shutil
import subprocess
import tempfile
import uuid


class WindowsIsolationUnavailable(RuntimeError):
    pass


_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
_CREATE_SUSPENDED = 0x00000004
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_NO_WINDOW = 0x08000000
_JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 258
_INFINITE = 0xFFFFFFFF
_OPEN_EXISTING = 3
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000
_FILE_ATTRIBUTE_DIRECTORY = 0x00000010
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_FILE_READ_ATTRIBUTES = 0x00000080
_MAX_STAGED_FILES = 50000
_MAX_STAGED_BYTES = 1024 * 1024 * 1024


class _SecurityCapabilities(ctypes.Structure):
    _fields_ = (
        ("AppContainerSid", ctypes.c_void_p),
        ("Capabilities", ctypes.c_void_p),
        ("CapabilityCount", wintypes.DWORD),
        ("Reserved", wintypes.DWORD),
    )


class _StartupInfo(ctypes.Structure):
    _fields_ = (
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
        ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    )


class _StartupInfoEx(ctypes.Structure):
    _fields_ = (("StartupInfo", _StartupInfo), ("lpAttributeList", ctypes.c_void_p))


class _ProcessInformation(ctypes.Structure):
    _fields_ = (
        ("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD),
    )


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = (
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    )


class _IoCounters(ctypes.Structure):
    _fields_ = tuple((name, ctypes.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount"))


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = (
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    )


class _FileTime(ctypes.Structure):
    _fields_ = (("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD))


class _ByHandleFileInformation(ctypes.Structure):
    _fields_ = (
        ("dwFileAttributes", wintypes.DWORD),
        ("ftCreationTime", _FileTime), ("ftLastAccessTime", _FileTime),
        ("ftLastWriteTime", _FileTime), ("dwVolumeSerialNumber", wintypes.DWORD),
        ("nFileSizeHigh", wintypes.DWORD), ("nFileSizeLow", wintypes.DWORD),
        ("nNumberOfLinks", wintypes.DWORD), ("nFileIndexHigh", wintypes.DWORD),
        ("nFileIndexLow", wintypes.DWORD),
    )


def _win_error(api):
    return WindowsIsolationUnavailable(
        "%s failed with Windows error %d" % (api, ctypes.get_last_error()))


def _system_path(kernel32, api):
    """Read an OS-owned system path, never a mutable inherited env value."""
    function = getattr(kernel32, api)
    required = function(None, 0)
    if not required:
        raise _win_error(api)
    buffer = ctypes.create_unicode_buffer(required + 1)
    written = function(buffer, len(buffer))
    if not written or written >= len(buffer):
        raise _win_error(api)
    return os.path.normpath(buffer.value)


def _apis():
    if os.name != "nt":
        raise WindowsIsolationUnavailable("Windows worker launcher used off Windows")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    required = (
        (userenv, "CreateAppContainerProfile"),
        (userenv, "DeleteAppContainerProfile"),
        (kernel32, "InitializeProcThreadAttributeList"),
        (kernel32, "UpdateProcThreadAttribute"),
        (kernel32, "CreateProcessW"),
        (kernel32, "GetWindowsDirectoryW"),
        (kernel32, "GetSystemDirectoryW"),
        (kernel32, "GetFileInformationByHandle"),
        (kernel32, "GetFinalPathNameByHandleW"),
        (kernel32, "CreateJobObjectW"),
        (kernel32, "SetInformationJobObject"),
        (kernel32, "AssignProcessToJobObject"),
        (kernel32, "ResumeThread"),
        (advapi32, "ConvertSidToStringSidW"),
        (advapi32, "ConvertStringSecurityDescriptorToSecurityDescriptorW"),
        (advapi32, "GetSecurityDescriptorDacl"),
        (advapi32, "SetNamedSecurityInfoW"),
        (advapi32, "OpenProcessToken"),
        (advapi32, "CreateRestrictedToken"),
        (advapi32, "CreateProcessAsUserW"),
    )
    if any(not hasattr(dll, name) for dll, name in required):
        raise WindowsIsolationUnavailable("required AppContainer/Job APIs are unavailable")
    userenv.CreateAppContainerProfile.argtypes = (
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    userenv.DeleteAppContainerProfile.argtypes = (wintypes.LPCWSTR,)
    userenv.DeleteAppContainerProfile.restype = ctypes.c_long
    kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.InitializeProcThreadAttributeList.argtypes = (
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(ctypes.c_size_t))
    kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    kernel32.UpdateProcThreadAttribute.argtypes = (
        ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
        ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p)
    kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
    kernel32.DeleteProcThreadAttributeList.argtypes = (ctypes.c_void_p,)
    kernel32.DeleteProcThreadAttributeList.restype = None
    kernel32.CreatePipe.argtypes = (
        ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE),
        ctypes.c_void_p, wintypes.DWORD)
    kernel32.CreatePipe.restype = wintypes.BOOL
    kernel32.SetHandleInformation.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD)
    kernel32.SetHandleInformation.restype = wintypes.BOOL
    kernel32.CreateFileW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.GetFileInformationByHandle.argtypes = (
        wintypes.HANDLE, ctypes.POINTER(_ByHandleFileInformation))
    kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel32.GetFileAttributesW.argtypes = (wintypes.LPCWSTR,)
    kernel32.GetFileAttributesW.restype = wintypes.DWORD
    kernel32.GetFinalPathNameByHandleW.argtypes = (
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    kernel32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    kernel32.GetLongPathNameW.argtypes = (
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    kernel32.GetLongPathNameW.restype = wintypes.DWORD
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.CreateProcessW.argtypes = (
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
        ctypes.c_void_p, ctypes.POINTER(_ProcessInformation))
    kernel32.CreateProcessW.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.argtypes = ()
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD))
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.CreateRestrictedToken.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
        ctypes.POINTER(wintypes.HANDLE))
    advapi32.CreateRestrictedToken.restype = wintypes.BOOL
    advapi32.CreateProcessAsUserW.argtypes = (
        wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p,
        wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(_ProcessInformation))
    advapi32.CreateProcessAsUserW.restype = wintypes.BOOL
    kernel32.GetWindowsDirectoryW.argtypes = (wintypes.LPWSTR, wintypes.UINT)
    kernel32.GetWindowsDirectoryW.restype = wintypes.UINT
    kernel32.GetSystemDirectoryW.argtypes = (wintypes.LPWSTR, wintypes.UINT)
    kernel32.GetSystemDirectoryW.restype = wintypes.UINT
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = (
        wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = (
        ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR))
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi32.FreeSid.argtypes = (ctypes.c_void_p,)
    advapi32.FreeSid.restype = ctypes.c_void_p
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD))
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    advapi32.GetSecurityDescriptorDacl.argtypes = (
        ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL))
    advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    advapi32.SetNamedSecurityInfoW.argtypes = (
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    return kernel32, userenv, advapi32


def _file_attributes(kernel32, path):
    value = kernel32.GetFileAttributesW(path)
    if value == 0xFFFFFFFF:
        raise _win_error("GetFileAttributesW")
    return value


def _reject_reparse(kernel32, path):
    if _file_attributes(kernel32, path) & _FILE_ATTRIBUTE_REPARSE_POINT:
        raise WindowsIsolationUnavailable("reparse points are not allowed in worker staging")


def _scan_tree(kernel32, root):
    """List a tree without descending into links/junctions or special files."""
    entries = []
    pending = [root]
    while pending:
        directory = pending.pop()
        _reject_reparse(kernel32, directory)
        entries.append(directory)
        with os.scandir(directory) as children:
            for child in children:
                path = child.path
                attributes = _file_attributes(kernel32, path)
                if attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
                    raise WindowsIsolationUnavailable(
                        "reparse points are not allowed in worker staging")
                entries.append(path)
                if attributes & _FILE_ATTRIBUTE_DIRECTORY:
                    pending.append(path)
                elif not child.is_file(follow_symlinks=False):
                    raise WindowsIsolationUnavailable(
                        "worker runtime contains a non-regular file")
                if len(entries) > _MAX_STAGED_FILES:
                    raise WindowsIsolationUnavailable("private worker runtime has too many entries")
    return entries


def _long_path(kernel32, path):
    """Expand 8.3 short components (e.g. C:\\Users\\RUNNER~1) without resolving links."""
    size = 512
    while size <= 32768:
        buffer = ctypes.create_unicode_buffer(size)
        length = kernel32.GetLongPathNameW(path, buffer, size)
        if not length:
            raise _win_error("GetLongPathNameW")
        if length < size:
            return buffer.value
        size = length + 1
    raise WindowsIsolationUnavailable("worker stage path exceeds Windows path limits")


def _reject_reparse_ancestors(kernel32, path):
    current = os.path.abspath(path)
    while True:
        _reject_reparse(kernel32, current)
        parent = os.path.dirname(current)
        if parent == current:
            return
        current = parent


def _handle_value(handle):
    """HANDLE objects and raw ints (ctypes restype HANDLE returns int) alike."""
    return getattr(handle, "value", handle)


def _final_path(kernel32, handle):
    size = 512
    while size <= 32768:
        buffer = ctypes.create_unicode_buffer(size)
        length = kernel32.GetFinalPathNameByHandleW(handle, buffer, size, 0)
        if not length:
            raise _win_error("GetFinalPathNameByHandleW")
        if length < size:
            return os.path.normcase(buffer.value.rstrip("\\"))
        size = length + 1
    raise WindowsIsolationUnavailable("worker source path exceeds Windows path limits")


def read_plugin_snapshot(path, plugin_root, limit):
    """Read a stable regular source file under the canonical plugin root."""
    kernel32, _userenv, _advapi32 = _apis()
    source = os.path.abspath(os.fspath(path))
    root = os.path.abspath(os.fspath(plugin_root))
    try:
        if os.path.commonpath((os.path.normcase(root), os.path.normcase(source))) != os.path.normcase(root):
            raise WindowsIsolationUnavailable("plugin is outside the approved plugin root")
    except ValueError as error:
        raise WindowsIsolationUnavailable("plugin is outside the approved plugin root") from error

    root_handle = kernel32.CreateFileW(
        root, _FILE_READ_ATTRIBUTES, 1, None, _OPEN_EXISTING,
        _FILE_FLAG_OPEN_REPARSE_POINT | _FILE_FLAG_BACKUP_SEMANTICS, None)
    if root_handle == wintypes.HANDLE(-1).value:
        raise _win_error("CreateFileW(plugin root)")
    source_handle = None
    try:
        root_info = _ByHandleFileInformation()
        if not kernel32.GetFileInformationByHandle(root_handle, ctypes.byref(root_info)):
            raise _win_error("GetFileInformationByHandle(plugin root)")
        if not root_info.dwFileAttributes & _FILE_ATTRIBUTE_DIRECTORY or root_info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
            raise WindowsIsolationUnavailable("approved plugin root is not a real directory")
        canonical_root = _final_path(kernel32, root_handle)
        source_handle = kernel32.CreateFileW(
            source, 0x80000000, 1, None, _OPEN_EXISTING,
            _FILE_FLAG_OPEN_REPARSE_POINT | _FILE_FLAG_SEQUENTIAL_SCAN, None)
        if source_handle == wintypes.HANDLE(-1).value:
            source_handle = None
            raise _win_error("CreateFileW(plugin source)")
        source_info = _ByHandleFileInformation()
        if not kernel32.GetFileInformationByHandle(source_handle, ctypes.byref(source_info)):
            raise _win_error("GetFileInformationByHandle(plugin source)")
        size = (source_info.nFileSizeHigh << 32) | source_info.nFileSizeLow
        if (source_info.dwFileAttributes & (_FILE_ATTRIBUTE_DIRECTORY | _FILE_ATTRIBUTE_REPARSE_POINT)
                or source_info.nNumberOfLinks != 1
                or size > limit or not source.lower().endswith((".py", ".plugin"))):
            raise WindowsIsolationUnavailable(
                "plugin source is not a singly-linked bounded regular .py/.plugin file")
        canonical_source = _final_path(kernel32, source_handle)
        if not canonical_source.startswith(canonical_root.rstrip("\\") + "\\"):
            raise WindowsIsolationUnavailable("plugin source resolves outside the approved root")
        import msvcrt
        fd = msvcrt.open_osfhandle(int(source_handle), os.O_RDONLY | os.O_BINARY)
        source_handle = None  # The CRT descriptor owns the Win32 handle now.
        try:
            chunks = []
            remaining = limit + 1
            while remaining:
                chunk = os.read(fd, min(1024 * 1024, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            content = b"".join(chunks)
            if len(content) > limit:
                raise WindowsIsolationUnavailable("plugin source exceeds its size limit")
            return content
        finally:
            os.close(fd)
    finally:
        if source_handle:
            kernel32.CloseHandle(source_handle)
        kernel32.CloseHandle(root_handle)


def _current_user_sid_string(kernel32, advapi32):
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)
    ):
        raise _win_error("OpenProcessToken(query)")
    try:
        needed = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))
        if not 0 < needed.value <= 4096:
            raise WindowsIsolationUnavailable("token user size cannot be verified")
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(
            token, 1, buffer, needed.value, ctypes.byref(needed)
        ):
            raise _win_error("GetTokenInformation(TokenUser)")
        # TOKEN_USER starts with SID_AND_ATTRIBUTES { PSID Sid; DWORD Attributes; }
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents.value
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise _win_error("ConvertSidToStringSidW(user)")
        try:
            value = text.value
        finally:
            kernel32.LocalFree(text)
        if not value or not value.startswith("S-1-"):
            raise WindowsIsolationUnavailable("token user SID is invalid")
        return value
    finally:
        kernel32.CloseHandle(token)


def _stage_runtime(app_exe, plugin_source, appcontainer_sid, kernel32, advapi32):
    app_exe = os.path.realpath(app_exe)
    app_dir = os.path.dirname(app_exe)
    source_python = os.path.join(app_dir, "python")
    if (not os.path.isfile(app_exe) or not os.path.isdir(source_python)
            or os.path.islink(source_python)):
        raise WindowsIsolationUnavailable("installed client worker runtime is incomplete")
    _reject_reparse(kernel32, source_python)

    total_bytes = os.path.getsize(app_exe)
    file_count = 1
    for name in os.listdir(app_dir):
        candidate = os.path.join(app_dir, name)
        if name.lower().endswith(".dll"):
            _reject_reparse(kernel32, candidate)
            if not os.path.isfile(candidate):
                raise WindowsIsolationUnavailable("client DLL staging source is not a regular file")
            total_bytes += os.path.getsize(candidate)
            file_count += 1
            if total_bytes > _MAX_STAGED_BYTES or file_count > _MAX_STAGED_FILES:
                raise WindowsIsolationUnavailable("private worker runtime exceeds staging limits")
    source_entries = _scan_tree(kernel32, source_python)
    for candidate in source_entries[1:]:
        if os.path.isfile(candidate):
            total_bytes += os.path.getsize(candidate)
        file_count += 1
        if total_bytes > _MAX_STAGED_BYTES or file_count > _MAX_STAGED_FILES:
            raise WindowsIsolationUnavailable("private worker runtime exceeds staging limits")

    # AppContainer must never receive access to the shared install tree.
    # Stage only the worker executable, its same-directory DLLs, and Python.
    stage = tempfile.mkdtemp(prefix="oxd-worker-")
    try:
        # TEMP often contains 8.3 short names (C:\Users\RUNNER~1, profile names
        # with spaces); expand them before comparing with the resolved path so
        # only real junctions/symlinks are rejected.
        long_stage = _long_path(kernel32, os.path.abspath(stage))
        if os.path.normcase(os.path.realpath(stage)) != os.path.normcase(long_stage):
            raise WindowsIsolationUnavailable("worker stage path traverses a reparse point")
        _reject_reparse_ancestors(kernel32, long_stage)
        stage = long_stage
        staged_exe = os.path.join(stage, os.path.basename(app_exe))
        shutil.copy2(app_exe, staged_exe, follow_symlinks=False)
        for name in os.listdir(app_dir):
            path = os.path.join(app_dir, name)
            if name.lower().endswith(".dll"):
                _reject_reparse(kernel32, path)
                if os.path.isfile(path):
                    shutil.copy2(path, os.path.join(stage, name), follow_symlinks=False)
        shutil.copytree(source_python, os.path.join(stage, "python"), symlinks=True)
        worker_dir = os.path.join(stage, "python", "extera")
        if not os.path.isfile(os.path.join(worker_dir, "isolated_plugin_worker.py")):
            raise WindowsIsolationUnavailable("staged Python worker module is missing")
        if not isinstance(plugin_source, bytes) or len(plugin_source) > 16 * 1024 * 1024:
            raise WindowsIsolationUnavailable("worker source snapshot is invalid or too large")
        with open(os.path.join(worker_dir, "plugin.py"), "xb") as target:
            target.write(plugin_source)

        # Include the plugin snapshot itself in the explicit AppContainer ACL.
        # Scanning before writing it left this file with only the temporary
        # directory's inherited ACL, which can make the worker fail to import
        # it (or, on a differently configured temp directory, grant too much).
        staged_entries = _scan_tree(kernel32, stage)

        # Add only read/execute rights for this unique AppContainer SID. The
        # current user and SYSTEM retain their existing private-stage access.
        app_sid_string = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(
            appcontainer_sid, ctypes.byref(app_sid_string)
        ):
            raise _win_error("ConvertSidToStringSidW")
        descriptor = ctypes.c_void_p()
        # The worker runs with a LUA token in which Administrators is
        # deny-only, and files created by an elevated client are owned by
        # Administrators, so OWNER RIGHTS alone would not cover it. Grant the
        # user's own SID read/execute explicitly.
        user_sid = _current_user_sid_string(kernel32, advapi32)
        sddl = (
            "D:P(A;OICI;GA;;;SY)(A;OICI;GA;;;BA)(A;OICI;GA;;;OW)"
            "(A;OICI;GRGX;;;%s)(A;OICI;GRGX;;;%s)" % (user_sid, app_sid_string.value)
        )
        try:
            if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl, 1, ctypes.byref(descriptor), None
            ):
                raise _win_error("ConvertStringSecurityDescriptorToSecurityDescriptorW")
            dacl = ctypes.c_void_p()
            dacl_present = wintypes.BOOL()
            dacl_defaulted = wintypes.BOOL()
            if not advapi32.GetSecurityDescriptorDacl(
                descriptor, ctypes.byref(dacl_present), ctypes.byref(dacl),
                ctypes.byref(dacl_defaulted)
            ) or not dacl_present.value or not dacl:
                raise WindowsIsolationUnavailable("worker staging DACL could not be constructed")
        finally:
            kernel32.LocalFree(app_sid_string)
        for path in staged_entries:
            result = advapi32.SetNamedSecurityInfoW(
                path, _SE_FILE_OBJECT,
                _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, dacl, None,
            )
            if result:
                raise WindowsIsolationUnavailable(
                    "SetNamedSecurityInfoW failed with Windows error %d" % result)
        kernel32.LocalFree(descriptor)
        return stage, staged_exe
    except Exception:
        if 'descriptor' in locals() and descriptor:
            kernel32.LocalFree(descriptor)
        shutil.rmtree(stage, ignore_errors=True)
        raise


class _NativeProcess:
    """Popen-like owner for the process, IPC streams and kill-on-close Job."""

    def __init__(self, process_info, job, stdin, stdout, profile_name, profile_sid, stage, userenv, advapi32, kernel32):
        self._process = process_info.hProcess
        self._thread = process_info.hThread
        self._job = job
        self.stdin = stdin
        self.stdout = stdout
        self.pid = process_info.dwProcessId
        self._sid = profile_sid
        self._advapi32 = advapi32
        self._profile_name = profile_name
        self._stage = stage
        self._userenv = userenv
        self._kernel32 = kernel32
        self._exit_code = None
        self._closed = False

    def poll(self):
        if self._exit_code is not None:
            return self._exit_code
        result = self._kernel32.WaitForSingleObject(self._process, 0)
        if result == _WAIT_TIMEOUT:
            return None
        if result != _WAIT_OBJECT_0:
            raise _win_error("WaitForSingleObject")
        value = wintypes.DWORD()
        if not self._kernel32.GetExitCodeProcess(self._process, ctypes.byref(value)):
            raise _win_error("GetExitCodeProcess")
        self._exit_code = value.value
        return self._exit_code

    def wait(self, timeout=None):
        wait_ms = _INFINITE if timeout is None else max(0, int(timeout * 1000))
        result = self._kernel32.WaitForSingleObject(self._process, wait_ms)
        if result == _WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired("oxDesktop isolated plugin worker", timeout)
        if result != _WAIT_OBJECT_0:
            raise _win_error("WaitForSingleObject")
        return self.poll()

    def terminate(self):
        if self._job and self._kernel32.TerminateJobObject(self._job, 1):
            return
        if not self._kernel32.TerminateProcess(self._process, 1):
            raise _win_error("TerminateProcess")

    kill = terminate

    def close(self):
        if self._closed:
            return
        self._closed = True
        failures = []
        for stream in (self.stdin, self.stdout):
            try:
                stream.close()
            except Exception:
                failures.append("pipe close")
        if self._job:
            job = self._job
            if not self._kernel32.CloseHandle(job):
                failures.append("Job close")
                # If closing the kill-on-close job failed, explicitly stop
                # only this worker before releasing the process handle.
                if not self._kernel32.TerminateJobObject(job, 1):
                    failures.append("Job termination")
                elif self._kernel32.CloseHandle(job):
                    self._job = None
            else:
                self._job = None
        if self._process:
            wait_result = self._kernel32.WaitForSingleObject(self._process, 5000)
            if wait_result != _WAIT_OBJECT_0:
                if not self._kernel32.TerminateProcess(self._process, 1):
                    failures.append("worker termination")
                wait_result = self._kernel32.WaitForSingleObject(self._process, 5000)
            if wait_result != _WAIT_OBJECT_0:
                # Keep the stage and process handle alive if termination could
                # not be confirmed. Removing the executable/runtime while it
                # may still be running would break the containment lifecycle.
                self._closed = False
                failures.append("worker exit could not be confirmed; staging retained")
                raise WindowsIsolationUnavailable(
                    "worker cleanup incomplete: " + ", ".join(failures))
        for handle_name in ("_thread", "_process"):
            handle = getattr(self, handle_name)
            if handle:
                if not self._kernel32.CloseHandle(handle):
                    failures.append("process handle close")
                else:
                    setattr(self, handle_name, None)
        if self._profile_name:
            if self._userenv.DeleteAppContainerProfile(self._profile_name) != 0:
                failures.append("AppContainer profile removal")
            else:
                self._profile_name = None
        if self._sid:
            if self._advapi32.FreeSid(self._sid):
                failures.append("AppContainer SID release")
            else:
                self._sid = None
        if self._stage:
            shutil.rmtree(self._stage, ignore_errors=True)
            if os.path.exists(self._stage):
                failures.append("private staging cleanup")
            else:
                self._stage = None
        if failures:
            # Keep ownership of any resource whose cleanup failed so callers
            # can retry close(). Marking the object closed here would make
            # subsequent calls silently skip cleanup and leak the Job,
            # profile, SID, process handles, or staged runtime permanently.
            self._closed = False
            raise WindowsIsolationUnavailable(
                "worker cleanup incomplete: " + ", ".join(failures))
        self._closed = True


def launch(app_exe, plugin_source):
    """Create a no-capability AppContainer worker and a kill-on-close Job.

    The process remains suspended until Job assignment and all launch policy
    setup have succeeded. IPC handles are inherited through an explicit handle
    allowlist. Any unsupported ACL, API, or process setup fails closed.
    """
    kernel32, userenv, advapi32 = _apis()
    profile_name = "oxd-worker-" + uuid.uuid4().hex
    sid = ctypes.c_void_p()
    hr = userenv.CreateAppContainerProfile(
        profile_name, "oxDesktop plugin worker", "Restricted plugin worker",
        None, 0, ctypes.byref(sid),
    )
    if hr != 0:
        raise WindowsIsolationUnavailable("CreateAppContainerProfile failed with HRESULT 0x%08X" % (hr & 0xFFFFFFFF))
    stage = None
    process_info = _ProcessInformation()
    job = None
    attribute_list = None
    pipe_handles = []
    stdin = None
    stdout = None
    worker_token = wintypes.HANDLE()
    try:
        stage, staged_exe = _stage_runtime(
            app_exe, plugin_source, sid, kernel32, advapi32)

        # Parent pipe ends are non-inheritable. Only child stdin/stdout/stderr
        # handles are admitted through PROC_THREAD_ATTRIBUTE_HANDLE_LIST.
        class _SecurityAttributes(ctypes.Structure):
            _fields_ = (("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL))
        sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), None, True)
        child_stdin = wintypes.HANDLE()
        parent_stdin = wintypes.HANDLE()
        child_stdout = wintypes.HANDLE()
        parent_stdout = wintypes.HANDLE()
        if not kernel32.CreatePipe(ctypes.byref(child_stdin), ctypes.byref(parent_stdin), ctypes.byref(sa), 0):
            raise _win_error("CreatePipe(stdin)")
        pipe_handles.extend((child_stdin, parent_stdin))
        if not kernel32.CreatePipe(ctypes.byref(parent_stdout), ctypes.byref(child_stdout), ctypes.byref(sa), 0):
            raise _win_error("CreatePipe(stdout)")
        pipe_handles.extend((child_stdout, parent_stdout))
        for handle in (parent_stdin, parent_stdout):
            if not kernel32.SetHandleInformation(handle, 1, 0):
                raise _win_error("SetHandleInformation")
        null_handle = kernel32.CreateFileW(
            "NUL", 0x40000000, 3, ctypes.byref(sa), 3, 0x80, None)
        if null_handle == wintypes.HANDLE(-1).value:
            raise _win_error("CreateFileW(NUL)")
        pipe_handles.append(null_handle)

        count = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(count)
        )
        attribute_list = ctypes.create_string_buffer(count.value)
        if not kernel32.InitializeProcThreadAttributeList(
            attribute_list, 2, 0, ctypes.byref(count)
        ):
            raise _win_error("InitializeProcThreadAttributeList")
        caps = _SecurityCapabilities(sid, None, 0, 0)
        if not kernel32.UpdateProcThreadAttribute(
            attribute_list, 0, _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
            ctypes.byref(caps), ctypes.sizeof(caps), None, None
        ):
            raise _win_error("UpdateProcThreadAttribute(SecurityCapabilities)")
        allowed_handles = (wintypes.HANDLE * 3)(child_stdin, child_stdout, null_handle)
        if not kernel32.UpdateProcThreadAttribute(
            attribute_list, 0, _PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
            allowed_handles, ctypes.sizeof(allowed_handles), None, None
        ):
            raise _win_error("UpdateProcThreadAttribute(HandleList)")

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise _win_error("CreateJobObjectW")
        limits = _ExtendedLimitInformation()
        limits.BasicLimitInformation.LimitFlags = (
            _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            | _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            | _JOB_OBJECT_LIMIT_PROCESS_MEMORY
        )
        limits.BasicLimitInformation.ActiveProcessLimit = 1
        limits.ProcessMemoryLimit = 1024 * 1024 * 1024
        if not kernel32.SetInformationJobObject(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            raise _win_error("SetInformationJobObject")

        startup = _StartupInfoEx()
        startup.StartupInfo.cb = ctypes.sizeof(_StartupInfoEx)
        startup.StartupInfo.dwFlags = 0x00000100  # STARTF_USESTDHANDLES
        startup.StartupInfo.hStdInput = child_stdin
        startup.StartupInfo.hStdOutput = child_stdout
        startup.StartupInfo.hStdError = null_handle
        startup.lpAttributeList = ctypes.cast(attribute_list, ctypes.c_void_p)
        command = ctypes.create_unicode_buffer(
            subprocess.list2cmdline([staged_exe, "--oxd-isolated-plugin-worker"]))
        system_root = _system_path(kernel32, "GetWindowsDirectoryW")
        system_directory = _system_path(kernel32, "GetSystemDirectoryW")
        environment = {
            "PATH": os.pathsep.join((stage, system_directory)),
            "SystemRoot": system_root,
            "WINDIR": system_root,
            "PYTHONDONTWRITEBYTECODE": "1",
            # CreateProcessW rewrites these to the AppContainer's private
            # Packages\<sid>\AC folders and fails with ERROR_ENVVAR_NOT_FOUND
            # (203) when they are absent. Seed them with the private stage so
            # no host profile path is ever placed in the block.
            "LOCALAPPDATA": stage,
            "TEMP": stage,
            "TMP": stage,
        }
        env = "\0".join(
            "%s=%s" % (key, environment[key])
            for key in sorted(environment, key=str.casefold)
        ) + "\0\0"
        # Derive a non-elevated LUA token from our own: if the client runs as
        # administrator (or UAC is off), the AppContainer must still not
        # inherit an elevated token. A restricted version of the caller's
        # token needs no SeAssignPrimaryTokenPrivilege.
        own_token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), 0x0001 | 0x0002 | 0x0008,
            ctypes.byref(own_token)
        ):
            raise _win_error("OpenProcessToken")
        try:
            if not advapi32.CreateRestrictedToken(
                own_token, 0x1 | 0x4,  # DISABLE_MAX_PRIVILEGE | LUA_TOKEN
                0, None, 0, None, 0, None, ctypes.byref(worker_token)
            ):
                raise _win_error("CreateRestrictedToken")
        finally:
            kernel32.CloseHandle(own_token)
        if not advapi32.CreateProcessAsUserW(
            worker_token, staged_exe, command, None, None, True,
            _CREATE_SUSPENDED | _CREATE_UNICODE_ENVIRONMENT
            | _EXTENDED_STARTUPINFO_PRESENT | _CREATE_NO_WINDOW,
            ctypes.create_unicode_buffer(env), stage,
            ctypes.byref(startup), ctypes.byref(process_info)
        ):
            raise _win_error("CreateProcessAsUserW(AppContainer)")
        if not kernel32.AssignProcessToJobObject(job, process_info.hProcess):
            raise _win_error("AssignProcessToJobObject")
        if kernel32.ResumeThread(process_info.hThread) == 0xFFFFFFFF:
            raise _win_error("ResumeThread")

        import msvcrt
        import os as _os
        stdin_fd = msvcrt.open_osfhandle(
            parent_stdin.value, _os.O_WRONLY | _os.O_BINARY)
        pipe_handles = [handle for handle in pipe_handles if _handle_value(handle) != parent_stdin.value]
        try:
            try:
                stdin = _os.fdopen(stdin_fd, "wb", buffering=0)
            except Exception:
                _os.close(stdin_fd)
                raise
            stdout_fd = msvcrt.open_osfhandle(
                parent_stdout.value, _os.O_RDONLY | _os.O_BINARY)
        except Exception:
            if stdin is not None:
                stdin.close()
            raise
        pipe_handles = [handle for handle in pipe_handles if _handle_value(handle) != parent_stdout.value]
        try:
            stdout = _os.fdopen(stdout_fd, "rb", buffering=0)
        except Exception:
            stdin.close()
            _os.close(stdout_fd)
            raise
        native = _NativeProcess(
            process_info, job, stdin, stdout, profile_name, sid, stage,
            userenv, advapi32, kernel32)
        process_info = _ProcessInformation()
        job = None
        sid = None
        profile_name = None
        stage = None
        stdin = None
        stdout = None
        return native
    except Exception:
        worker_exited = not bool(process_info.hProcess)
        for stream in (stdin, stdout):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        if process_info.hProcess:
            if job and not kernel32.TerminateJobObject(job, 1):
                kernel32.TerminateProcess(process_info.hProcess, 1)
            wait_result = kernel32.WaitForSingleObject(
                process_info.hProcess, 5000)
            if wait_result != _WAIT_OBJECT_0:
                # Closing a kill-on-close Job is a final termination request,
                # but it is not proof that the worker has exited. Retain its
                # AppContainer profile and staged runtime unless the process
                # handle confirms termination below.
                if job:
                    kernel32.CloseHandle(job)
                    job = None
                kernel32.TerminateProcess(process_info.hProcess, 1)
                wait_result = kernel32.WaitForSingleObject(
                    process_info.hProcess, 5000)
            worker_exited = wait_result == _WAIT_OBJECT_0
            kernel32.CloseHandle(process_info.hProcess)
            kernel32.CloseHandle(process_info.hThread)
        if job:
            kernel32.CloseHandle(job)
        if sid and worker_exited:
            userenv.DeleteAppContainerProfile(profile_name)
        if sid:
            advapi32.FreeSid(sid)
        if stage and worker_exited:
            shutil.rmtree(stage, ignore_errors=True)
        raise
    finally:
        if worker_token:
            kernel32.CloseHandle(worker_token)
        if attribute_list:
            kernel32.DeleteProcThreadAttributeList(attribute_list)
        for handle in pipe_handles:
            if handle:
                kernel32.CloseHandle(handle)
