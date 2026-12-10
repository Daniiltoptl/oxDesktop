"""Worker entry point for the restricted plugin API v1.

Only the client-side launcher may start this module, inside a verified OS
policy. This script provides no containment of its own; direct execution is
not a sandbox. The manager may start it only through the OS policy launcher
and explicit versioned broker protocol below.
"""

import importlib.util
import io
import os
import re
import sys
import threading
import traceback

import isolation_protocol as protocol
import isolated_plugin_sdk


MAX_CAPABILITIES = protocol.CAPABILITIES
_IPC_STDOUT = sys.stdout
PLUGIN_ENTRY = (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin.py")
    if sys.platform == "win32"
    else "/plugin/main.py"
)


def _read_frame():
    raw = sys.stdin.buffer.readline(protocol.MAX_FRAME_BYTES + 2)
    if not raw:
        raise protocol.ProtocolError("broker closed IPC")
    if len(raw) > protocol.MAX_FRAME_BYTES + 1 or not raw.endswith(b"\n"):
        raise protocol.ProtocolError("oversized or incomplete IPC frame")
    return protocol.decode_frame(raw)


def _write_frame(message):
    _IPC_STDOUT.buffer.write(protocol.encode_frame(message))
    _IPC_STDOUT.buffer.flush()


def _tmpfs_size_bytes(value):
    match = re.fullmatch(r"([0-9]+)([kKmMgG]?)", value)
    if match is None:
        raise PermissionError("worker tmpfs size option is malformed")
    multiplier = {
        "": 1,
        "k": 1024,
        "m": 1024 * 1024,
        "g": 1024 * 1024 * 1024,
    }[match.group(2).lower()]
    return int(match.group(1)) * multiplier


class _PluginLogStream(io.TextIOBase):
    def __init__(self, api):
        self._api = api
        self._pending = ""
        self._lock = threading.Lock()

    def write(self, text):
        with self._lock:
            text = str(text)
            self._pending += text
            while "\n" in self._pending:
                line, self._pending = self._pending.split("\n", 1)
                if line:
                    self._api.log(line)
            if len(self._pending) >= protocol.MAX_LOG_CHARS:
                self._api.log(self._pending[:protocol.MAX_LOG_CHARS])
                self._pending = self._pending[protocol.MAX_LOG_CHARS:]
            return len(text)

    def flush(self):
        with self._lock:
            if self._pending:
                self._api.log(self._pending[:protocol.MAX_LOG_CHARS])
                self._pending = ""


class _Transport:
    def __init__(self, plugin_id, capabilities):
        self.plugin_id = plugin_id
        self.capabilities = frozenset(capabilities)
        self.next_id = 1
        self.lock = threading.Lock()

    def call(self, capability, args):
        if capability not in self.capabilities:
            raise PermissionError("capability is not granted")
        with self.lock:
            request_id = self.next_id
            self.next_id += 1
            _write_frame(protocol.validate_request(protocol.decode_frame(
                protocol.request(request_id, capability, args))))
            response = protocol.validate_response(_read_frame(), request_id)
            if not response["ok"]:
                raise PermissionError(response["error"])
            return response["result"]


def _verify_os_boundary():
    """Refuse to execute plugin code unless minimum OS confinement is visible."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.IsProcessInJob.argtypes = (
            wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
        kernel32.IsProcessInJob.restype = wintypes.BOOL
        kernel32.QueryInformationJobObject.argtypes = (
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD))
        kernel32.QueryInformationJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        advapi32.OpenProcessToken.argtypes = (
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = (
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD))
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)
        ):
            raise PermissionError("worker process token cannot be inspected")
        try:
            value = wintypes.DWORD()
            size = wintypes.DWORD()
            # TokenIsAppContainer = 29. A normal/restricted desktop token is
            # not accepted as a substitute for an AppContainer identity.
            if not advapi32.GetTokenInformation(
                token, 29, ctypes.byref(value), ctypes.sizeof(value), ctypes.byref(size)
            ) or not value.value:
                raise PermissionError("worker is not running in an AppContainer")
            elevated = wintypes.DWORD()
            if not advapi32.GetTokenInformation(
                token, 20, ctypes.byref(elevated), ctypes.sizeof(elevated), ctypes.byref(size)
            ) or elevated.value:
                raise PermissionError("worker token is elevated or cannot be verified")
            restricted = wintypes.BOOL()
            if not advapi32.GetTokenInformation(
                token, 21, ctypes.byref(restricted), ctypes.sizeof(restricted), ctypes.byref(size)
            ) or not restricted.value:
                raise PermissionError("worker token is not restricted")
            # TokenCapabilities = 30; the no-network profile has no optional
            # capabilities. Reject profiles that grant any capability.
            needed = wintypes.DWORD()
            ctypes.set_last_error(0)
            capability_query_ok = advapi32.GetTokenInformation(
                token, 30, None, 0, ctypes.byref(needed))
            query_error = ctypes.get_last_error()
            if (capability_query_ok or query_error != 122
                    or needed.value < ctypes.sizeof(wintypes.DWORD)
                    or needed.value > 64 * 1024):
                raise PermissionError("worker capability list size cannot be verified")
            groups = ctypes.create_string_buffer(needed.value)
            if not advapi32.GetTokenInformation(
                token, 30, groups, needed.value, ctypes.byref(needed)
            ) or needed.value < ctypes.sizeof(wintypes.DWORD):
                raise PermissionError("worker capability list cannot be inspected")
            count = ctypes.cast(groups, ctypes.POINTER(wintypes.DWORD)).contents.value
            if count:
                raise PermissionError("worker AppContainer has optional capabilities")
            in_job = wintypes.BOOL()
            if not kernel32.IsProcessInJob(kernel32.GetCurrentProcess(), None, ctypes.byref(in_job)) or not in_job.value:
                raise PermissionError("worker is not assigned to a Job Object")
            class _BasicJobLimits(ctypes.Structure):
                _fields_ = (
                    ("per_process_time", ctypes.c_longlong),
                    ("per_job_time", ctypes.c_longlong),
                    ("flags", wintypes.DWORD),
                    ("minimum_working_set", ctypes.c_size_t),
                    ("maximum_working_set", ctypes.c_size_t),
                    ("active_process_limit", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t),
                    ("priority_class", wintypes.DWORD),
                    ("scheduling_class", wintypes.DWORD),
                )

            limits = _BasicJobLimits()
            if not kernel32.QueryInformationJobObject(
                None, 2, ctypes.byref(limits), ctypes.sizeof(limits), None
            ):
                raise PermissionError("worker Job Object limits cannot be inspected")
            required_limits = 0x00002000 | 0x00000008 | 0x00000100
            if (limits.flags & required_limits) != required_limits or limits.active_process_limit != 1:
                raise PermissionError("worker Job Object kill/resource limits are missing")
            class _IoCounters(ctypes.Structure):
                _fields_ = tuple((name, ctypes.c_ulonglong) for name in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount"))

            class _ExtendedJobLimits(ctypes.Structure):
                _fields_ = (
                    ("BasicLimitInformation", _BasicJobLimits),
                    ("IoInfo", _IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                )

            extended = _ExtendedJobLimits()
            if not kernel32.QueryInformationJobObject(
                None, 9, ctypes.byref(extended), ctypes.sizeof(extended), None
            ):
                raise PermissionError("worker Job Object extended limits cannot be inspected")
            if (not extended.ProcessMemoryLimit
                    or extended.ProcessMemoryLimit > 1024 * 1024 * 1024):
                raise PermissionError("worker Job Object process memory limit is missing or excessive")
        finally:
            kernel32.CloseHandle(token)
        if os.path.realpath(PLUGIN_ENTRY).lower() != PLUGIN_ENTRY.lower():
            raise PermissionError("worker plugin path is not the fixed broker mount")
        return

    if sys.platform.startswith("linux"):
        # The launcher builds a tmpfs root and binds the host network namespace
        # handle read-only at /host-netns. A distinct network namespace plus
        # no interfaces except loopback verifies the worker has no route to
        # host or external networks. The broker still owns the trusted policy.
        root_mount = None
        with open("/proc/self/mountinfo", encoding="ascii") as mounts:
            for line in mounts:
                fields = line.split()
                if len(fields) > 6 and fields[4] == "/":
                    separator = fields.index("-")
                    root_mount = fields[separator + 1]
                    break
        if root_mount != "tmpfs":
            raise PermissionError("worker root is not the isolated tmpfs mount")
        # The broker passes the identities of its own namespaces; plugin
        # code never sees them because they are removed before it runs.
        host_ids = {}
        for item in os.environ.pop("OXD_HOST_NS_IDS", "").split(","):
            parts = item.split(":")
            if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
                raise PermissionError("host namespace identities are malformed")
            host_ids[parts[0]] = (int(parts[1]), int(parts[2]))
        for namespace in ("net", "pid", "mnt", "user"):
            if namespace not in host_ids:
                raise PermissionError("host %s namespace identity is missing" % namespace)
            worker_ns = os.stat("/proc/self/ns/" + namespace)
            if (worker_ns.st_dev, worker_ns.st_ino) == host_ids[namespace]:
                raise PermissionError("worker %s namespace is not isolated" % namespace)
        with open("/proc/net/dev", encoding="ascii") as devices:
            interface_names = [
                line.split(":", 1)[0].strip()
                for line in devices.readlines()[2:]
                if ":" in line
            ]
        if any(name != "lo" for name in interface_names):
            raise PermissionError("worker network namespace exposes an interface")
        mounts = {}
        with open("/proc/self/mountinfo", encoding="ascii") as source:
            for line in source:
                fields = line.split()
                if len(fields) < 10 or "-" not in fields:
                    raise PermissionError("worker mount table is malformed")
                mountpoint = fields[4]
                for encoded, decoded in (("\\040", " "), ("\\011", "\t"), ("\\134", "\\")):
                    mountpoint = mountpoint.replace(encoded, decoded)
                if mountpoint in mounts:
                    raise PermissionError("worker mount table contains a stacked mount")
                separator = fields.index("-")
                super_options = fields[separator + 3].split(",") if len(fields) > separator + 3 else []
                mounts[mountpoint] = (
                    fields[5].split(","), fields[separator + 1], super_options)
        # bubblewrap's --dev binds these standard device nodes and a private
        # devpts. /dev/tty has no controlling terminal under --new-session.
        dev_mounts = {
            "/dev/null", "/dev/zero", "/dev/full", "/dev/random",
            "/dev/urandom", "/dev/tty", "/dev/pts",
        }
        allowed_mounts = dev_mounts | {
            "/", "/proc", "/dev", "/tmp", "/usr", "/lib", "/lib64", "/bin",
            "/runtime", "/runtime/lib", "/runtime/python", "/runtime/python311",
            "/runtime/oxd-plugin-worker", "/plugin/main.py",
        }
        unapproved = set(mounts) - allowed_mounts
        if unapproved:
            raise PermissionError(
                "worker exposes an unapproved mount: %s"
                % ", ".join(sorted(unapproved)[:16]))
        required_mounts = {
            "/", "/proc", "/dev", "/tmp", "/runtime/oxd-plugin-worker",
            "/runtime/python", "/plugin/main.py", "/runtime/python311",
        }
        if not required_mounts.issubset(mounts):
            raise PermissionError("worker is missing a required isolated mount")
        if mounts.get("/plugin/main.py", ([], "", []))[0].count("ro") != 1:
            raise PermissionError("plugin entry point is not mounted read-only")
        if mounts.get("/runtime/oxd-plugin-worker", ([], "", []))[0].count("ro") != 1:
            raise PermissionError("worker executable is not mounted read-only")
        immutable_mounts = allowed_mounts - dev_mounts - {"/proc", "/dev", "/tmp"}
        if any("ro" not in mounts[path][0] for path in immutable_mounts if path in mounts):
            raise PermissionError("worker runtime or namespace mount is writable")
        if mounts.get("/", ([], "", []))[1] != "tmpfs" or mounts.get("/tmp", ([], "", []))[1] != "tmpfs":
            raise PermissionError("worker temporary filesystems are missing")
        if "ro" not in mounts["/"][0]:
            raise PermissionError("worker root filesystem is writable")
        for path, (options, _, _) in mounts.items():
            if "rw" in options and path not in dev_mounts | {"/tmp", "/dev", "/proc"}:
                raise PermissionError("worker has an unapproved writable mount")
        for path, limit in (("/", 256 * 1024 * 1024), ("/tmp", 64 * 1024 * 1024)):
            size_options = [option for option in mounts[path][2] if option.startswith("size=")]
            if (len(size_options) != 1
                    or _tmpfs_size_bytes(size_options[0].split("=", 1)[1]) > limit):
                raise PermissionError("worker temporary filesystem limit is missing")
        return

    raise PermissionError("OS-level plugin isolation is unsupported on this platform")


def _validate_init(message):
    if not isinstance(message, dict) or set(message) not in (
        {"version", "kind", "plugin_id", "capabilities"},
        {"version", "kind", "plugin_id", "capabilities", "mode"},
    ):
        raise protocol.ProtocolError("invalid worker initialization")
    mode = message.get("mode", "v1")
    if mode not in protocol.WORKER_MODES or mode == "v1" and "mode" in message:
        raise protocol.ProtocolError("unsupported worker mode")
    if message["version"] != protocol.PROTOCOL_VERSION or isinstance(message["version"], bool):
        raise protocol.ProtocolError("unsupported worker protocol version")
    if message["kind"] != "init":
        raise protocol.ProtocolError("expected worker initialization")
    plugin_id = message["plugin_id"]
    if not isinstance(plugin_id, str) or not plugin_id or len(plugin_id) > 128:
        raise protocol.ProtocolError("invalid plugin id")
    capabilities = message["capabilities"]
    if not isinstance(capabilities, list) or len(capabilities) > len(MAX_CAPABILITIES):
        raise protocol.ProtocolError("invalid capability grant")
    allowed = (protocol.COMPAT_CAPABILITIES if mode == "compat"
               else protocol.BASE_CAPABILITIES)
    if any(not isinstance(value, str) or value not in allowed for value in capabilities):
        raise protocol.ProtocolError("unsupported capability grant")
    if len(set(capabilities)) != len(capabilities):
        raise protocol.ProtocolError("duplicate capability grant")
    return plugin_id, capabilities, mode


def _validate_control(message):
    if not isinstance(message, dict) or set(message) != {
        "version", "kind", "action"
    }:
        raise protocol.ProtocolError("invalid worker control message")
    if (message["version"] != protocol.PROTOCOL_VERSION
            or isinstance(message["version"], bool)
            or message["kind"] != "control"
            or message["action"] not in ("start", "shutdown")):
        raise protocol.ProtocolError("unsupported worker control message")
    return message["action"]


def _load_plugin(api):
    if not os.path.isfile(PLUGIN_ENTRY) or not PLUGIN_ENTRY.lower().endswith(".py"):
        raise ValueError("isolated API v1 supports a single .py entry point")
    spec = importlib.util.spec_from_file_location("oxd_isolated_plugin", PLUGIN_ENTRY)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load isolated plugin entry point")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    callback = getattr(module, "on_start", None)
    if callback is not None:
        if not callable(callback):
            raise TypeError("on_start must be callable")
        callback(api)


def _read_control_or_event():
    message = _read_frame()
    if isinstance(message, dict) and message.get("kind") == "control":
        return "control", _validate_control(message)
    return "event", protocol.validate_event(message)


def _run_compat(plugin_id):
    """Host an ordinary BasePlugin until the broker asks to shut down."""
    import json
    import isolated_compat

    transport = isolated_plugin_sdk._transport
    saved_stdout, saved_stderr = sys.stdout, sys.stderr
    sys.stdout = _PluginLogStream(isolated_plugin_sdk.api)
    sys.stderr = sys.stdout
    try:
        isolated_compat.load(PLUGIN_ENTRY, plugin_id, transport)
    finally:
        sys.stdout.flush()
    hooks = isolated_compat.hooks()
    _write_frame({
        "version": protocol.PROTOCOL_VERSION,
        "kind": "idle",
        "hooks": hooks,
    })
    while True:
        kind, message = _read_control_or_event()
        if kind == "control":
            if message != "shutdown":
                raise protocol.ProtocolError("unexpected worker control message")
            try:
                isolated_compat.unload()
            except Exception:
                isolated_plugin_sdk.api.log(traceback.format_exc(limit=6))
            sys.stdout.flush()
            sys.stdout, sys.stderr = saved_stdout, saved_stderr
            return
        ok, result = True, None
        try:
            result = isolated_compat.handle(message["name"], message["data"])
            json.dumps(result, allow_nan=False)
        except Exception:
            ok, result = False, None
            isolated_plugin_sdk.api.log(
                "%s event failed:\n%s" % (message["name"], traceback.format_exc(limit=6)))
        sys.stdout.flush()
        current = isolated_compat.hooks()
        if current != hooks:
            hooks = current
            _write_frame({
                "version": protocol.PROTOCOL_VERSION,
                "kind": "idle",
                "hooks": hooks,
            })
        try:
            frame = protocol.event_result(message["id"], ok, result)
        except protocol.ProtocolError:
            frame = protocol.event_result(message["id"], False, None)
        _IPC_STDOUT.buffer.write(frame)
        _IPC_STDOUT.buffer.flush()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv:
        return 64
    try:
        _verify_os_boundary()
        plugin_id, capabilities, mode = _validate_init(_read_frame())
        transport = _Transport(plugin_id, capabilities)
        isolated_plugin_sdk._install_transport(transport)
        _write_frame({
            "version": protocol.PROTOCOL_VERSION,
            "kind": "ready",
            "plugin_id": plugin_id,
            "capabilities": capabilities,
        })
        if _validate_control(_read_frame()) != "start":
            raise protocol.ProtocolError("expected worker start command")
        if mode == "compat":
            _run_compat(plugin_id)
            _write_frame({
                "version": protocol.PROTOCOL_VERSION,
                "kind": "exit",
                "ok": True,
            })
            return 0
        saved_stdout, saved_stderr = sys.stdout, sys.stderr
        sys.stdout = _PluginLogStream(isolated_plugin_sdk.api)
        sys.stderr = sys.stdout
        try:
            _load_plugin(isolated_plugin_sdk.api)
        finally:
            sys.stdout.flush()
            sys.stdout, sys.stderr = saved_stdout, saved_stderr
        _write_frame({
            "version": protocol.PROTOCOL_VERSION,
            "kind": "idle",
        })
        if _validate_control(_read_frame()) != "shutdown":
            raise protocol.ProtocolError("expected worker shutdown command")
        _write_frame({
            "version": protocol.PROTOCOL_VERSION,
            "kind": "exit",
            "ok": True,
        })
        return 0
    except BaseException:
        # stderr is outside the IPC stream (the broker discards it in
        # production), so failures before the log transport exists, such as
        # a rejected OS boundary, stay diagnosable.
        try:
            traceback.print_exc(limit=12, file=sys.__stderr__)
        except BaseException:
            pass
        # A trace is sent through the explicit log capability. Never write
        # arbitrary plugin output into the IPC stream.
        try:
            isolated_plugin_sdk.api.log(traceback.format_exc(limit=12))
        except BaseException:
            pass
        try:
            _write_frame({
                "version": protocol.PROTOCOL_VERSION,
                "kind": "exit",
                "ok": False,
            })
        except BaseException:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
