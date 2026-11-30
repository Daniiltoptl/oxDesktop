"""Validate packaged Python activation-context binding on a Windows CI runner."""

import ctypes
from ctypes import wintypes
from pathlib import Path
import sys

from windows_pe import require_app_local_loader_flags


class ACTCTXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.ULONG),
        ("dwFlags", wintypes.DWORD),
        ("lpSource", wintypes.LPCWSTR),
        ("wProcessorArchitecture", wintypes.WORD),
        ("wLangId", wintypes.WORD),
        ("lpAssemblyDirectory", wintypes.LPCWSTR),
        ("lpResourceName", wintypes.LPCWSTR),
        ("lpApplicationName", wintypes.LPCWSTR),
        ("hModule", wintypes.HMODULE),
    ]


def check(root: Path) -> None:
    root = root.resolve()
    require_app_local_loader_flags((root / "oxDesktop.exe").read_bytes())
    print("DependentLoadFlags OK: 0x0A00")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateActCtxW.argtypes = [ctypes.POINTER(ACTCTXW)]
    kernel.CreateActCtxW.restype = wintypes.HANDLE
    kernel.ActivateActCtx.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t)]
    kernel.ActivateActCtx.restype = wintypes.BOOL
    kernel.DeactivateActCtx.argtypes = [wintypes.DWORD, ctypes.c_size_t]
    kernel.ReleaseActCtx.argtypes = [wintypes.HANDLE]
    kernel.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    kernel.LoadLibraryExW.restype = wintypes.HMODULE
    kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetModuleFileNameW.restype = wintypes.DWORD
    kernel.FreeLibrary.argtypes = [wintypes.HMODULE]

    for name in ("python311.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        if (root / name).exists():
            raise RuntimeError(f"Unexpected root DLL: {root / name}")

    context = ACTCTXW()
    context.cbSize = ctypes.sizeof(context)
    context.dwFlags = 0x4 | 0x8  # ASSEMBLY_DIRECTORY_VALID | RESOURCE_NAME_VALID
    context.lpSource = str(root / "oxDesktop.exe")
    context.lpAssemblyDirectory = str(root)
    context.lpResourceName = ctypes.cast(ctypes.c_void_p(1), wintypes.LPCWSTR)
    handle = kernel.CreateActCtxW(ctypes.byref(context))
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    cookie = ctypes.c_size_t()
    activated = False
    module = None
    try:
        if not kernel.ActivateActCtx(handle, ctypes.byref(cookie)):
            raise ctypes.WinError(ctypes.get_last_error())
        activated = True
        module = kernel.LoadLibraryExW("python311.dll", None, 0)
        if not module:
            raise ctypes.WinError(ctypes.get_last_error())
        filename = ctypes.create_unicode_buffer(32768)
        if not kernel.GetModuleFileNameW(module, filename, len(filename)):
            raise ctypes.WinError(ctypes.get_last_error())
        expected = root / "python" / "python311.dll"
        if Path(filename.value).resolve() != expected.resolve():
            raise RuntimeError(f"Python loaded from {filename.value}, expected {expected}")
        print(f"Python private assembly binding OK: {filename.value}")
    finally:
        if module:
            kernel.FreeLibrary(module)
        if activated:
            kernel.DeactivateActCtx(0, cookie.value)
        kernel.ReleaseActCtx(handle)


if __name__ == "__main__":
    check(Path(sys.argv[1]))
