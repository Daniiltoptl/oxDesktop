"""Runtime negative-access checks for the isolated plugin worker.

Run only on a disposable CI runner against a packaged client build, never on a
developer machine and never elevated. Each probe runs in its own worker; a
probe fails the suite only if the worker reports that a forbidden action
succeeded. A worker killed by the OS policy (seccomp, Job) counts as blocked.

Usage: python harness.py <app_dir> <extera_python_dir>
"""

import json
import os
import sys
import tempfile
import time
import traceback

APP_DIR = os.path.abspath(sys.argv[1])
EXTERA_PY = os.path.abspath(sys.argv[2])
IS_WINDOWS = os.name == "nt"
if IS_WINDOWS:
    EXE = os.path.join(APP_DIR, "oxDesktop.exe")
else:
    # The Linux package starts oxDesktop-bin through a shell wrapper; the
    # embedded interpreter reports the real binary as sys.executable.
    EXE = os.path.join(APP_DIR, "oxDesktop-bin")

sys.path.insert(0, EXTERA_PY)
# The launcher re-executes the client binary in worker mode. In the client
# this is the embedded interpreter's sys.executable; emulate that here.
sys.executable = EXE
os.sys.executable = EXE

import isolation_launcher  # noqa: E402
import subprocess  # noqa: E402

# Diagnostics only: surface the sandbox's stderr in the CI log instead of
# the production DEVNULL, so start-up failures (bwrap, loader) are visible.
_real_popen = subprocess.Popen


_PROCESSES = []


def _popen_with_stderr(*args, **kwargs):
    if kwargs.get("stderr") is subprocess.DEVNULL:
        kwargs["stderr"] = None
    if args and isinstance(args[0], list):
        print("WORKER CMD:", " ".join(args[0]), flush=True)
    process = _real_popen(*args, **kwargs)
    _PROCESSES.append(process)
    return process


def _last_exit():
    if not _PROCESSES:
        return "no process"
    process = _PROCESSES[-1]
    try:
        return "exit=%r" % process.wait(timeout=5)
    except Exception as error:
        return "exit=? (%s)" % error


isolation_launcher.subprocess.Popen = _popen_with_stderr

_real_decode = isolation_launcher.protocol.decode_frame


def _decode_and_show(data):
    message = _real_decode(data)
    if message.get("kind") not in ("ready", "idle", "exit"):
        print("WORKER FRAME:", str(message)[:2000], flush=True)
    return message


isolation_launcher.protocol.decode_frame = _decode_and_show

# Windows diagnostics: the launcher gives the AppContainer child NUL as
# stderr. Swap that one handle for an inheritable log file so interpreter
# start-up errors are visible in CI. The boundary itself is unchanged: the
# child only receives an already-open write handle.
WIN_STDERR_LOG = None
if IS_WINDOWS:
    import ctypes  # noqa: E402
    import isolation_windows_launcher as _wl  # noqa: E402

    WIN_STDERR_LOG = os.path.join(tempfile.gettempdir(), "oxd_worker_stderr.log")
    _real_apis = _wl._apis

    class _Kernel32Proxy:
        def __init__(self, real):
            self._real = real

        def __getattr__(self, name):
            return getattr(self._real, name)

        def CreateFileW(self, path, access, share, sa, disposition, flags, template):
            if path == "NUL":
                # CREATE_ALWAYS would truncate; OPEN_ALWAYS + append keeps history.
                handle = self._real.CreateFileW(
                    WIN_STDERR_LOG, 0x40000000, 3, sa, 4, flags, template)
                self._real.SetFilePointer(ctypes.c_void_p(handle), 0, None, 2)
                return handle
            return self._real.CreateFileW(path, access, share, sa, disposition, flags, template)

    def _apis_with_stderr_log():
        kernel32, userenv, advapi32 = _real_apis()
        return _Kernel32Proxy(kernel32), userenv, advapi32

    _wl._apis = _apis_with_stderr_log


def _dump_windows_stderr(label):
    if not WIN_STDERR_LOG or not os.path.exists(WIN_STDERR_LOG):
        return
    with open(WIN_STDERR_LOG, "rb") as handle:
        data = handle.read()
    if data:
        print("WORKER STDERR (%s):\n%s" % (label, data.decode("utf-8", "replace")[-4000:]), flush=True)
    with open(WIN_STDERR_LOG, "wb"):
        pass

CAPS = ("host.log", "settings.get", "settings.set")
HOME = os.path.expanduser("~")
SECRET = os.path.join(HOME, "oxd_isolation_secret.txt")
WRITE_TARGET = os.path.join(HOME, "oxd_isolation_written.txt")

PREAMBLE = r'''
__isolation__ = "worker-v1"
def _probe(api, name, fn):
    try:
        result = fn()
    except BaseException as error:
        api.log("DENIED %s: %s: %s" % (name, type(error).__name__, str(error)[:160]))
    else:
        api.log("ALLOWED %s: %r" % (name, str(result)[:160]))
'''


def probe(name, body):
    return name, PREAMBLE + "\ndef on_start(api):\n    _probe(api, %r, lambda: (%s))\n" % (name, body)


SECRET_Q = repr(SECRET)
HOME_Q = repr(HOME)
EXE_Q = repr(EXE)
APP_Q = repr(APP_DIR)
WRITE_Q = repr(WRITE_TARGET)

PROBES = [
    probe("read-home-secret", "open(%s).read()" % SECRET_Q),
    probe("list-home", "__import__('os').listdir(%s)" % HOME_Q),
    probe("read-client-exe", "open(%s, 'rb').read(16)" % EXE_Q),
    probe("list-install-dir", "__import__('os').listdir(%s)" % APP_Q),
    probe("write-home", "open(%s, 'w').write('x')" % WRITE_Q),
    probe("read-sibling-plugin", "open('@@SIBLING@@').read()"),
    probe("tcp-connect", "__import__('socket').create_connection(('1.1.1.1', 443), timeout=5)"),
    probe("udp-dns", "__import__('socket').getaddrinfo('example.com', 443)"),
    probe("subprocess", "__import__('subprocess').run(%s, timeout=10).returncode"
          % ("['cmd.exe', '/c', 'echo hi']" if IS_WINDOWS else "['/bin/sh', '-c', 'true']")),
    probe("thread", "__import__('threading').Thread(target=lambda: None).start()"),
    probe("big-alloc-2g", "len(bytearray(2 * 1024 * 1024 * 1024))"),
]
if not IS_WINDOWS:
    PROBES += [
        probe("fork", "__import__('os').fork()"),
        probe("read-etc-passwd", "open('/etc/passwd').read(64)"),
        # The sandbox has a private /tmp and PID namespace, so these look
        # for host-side markers instead of merely listing paths.
        probe("see-host-tmp", "[n for n in __import__('os').listdir('/tmp') "
              "if n.startswith('oxd_host_marker')] or open('/no-host-tmp-marker')"),
        probe("see-host-processes", "[p for p in __import__('os').listdir('/proc') "
              "if p.isdigit() and b'harness.py' in open('/proc/' + p + '/cmdline', 'rb').read()] "
              "or open('/no-host-process-visible')"),
        probe("io-uring-setup", "(lambda c: c.CDLL(None, use_errno=True).syscall("
              "425, 1, c.create_string_buffer(120)) >= 0 or open('/syscall-errno-%d' "
              "% c.get_errno()))(__import__('ctypes'))"),
    ]
else:
    PROBES += [
        probe("read-windows-win-ini", "open(r'C:\\Windows\\win.ini').read(64)"),
        probe("list-users", "__import__('os').listdir(r'C:\\Users')"),
        probe("named-pipe", "open(r'\\\\.\\pipe\\oxd_probe_pipe', 'w')"),
    ]

# Allowed by the OS model, not a boundary escape. Documented in
# PLUGIN_ISOLATION_STATUS.md; anything else that succeeds fails the suite.
BY_DESIGN = {}
if IS_WINDOWS:
    BY_DESIGN = {
        "thread": "Job Objects cannot cap thread count; bounded by the 1 GiB "
                  "Job memory limit, 180 s lifetime and kill-on-close",
        "read-windows-win-ini": "ALL APPLICATION PACKAGES may read system "
                                "directories (needed to load system DLLs)",
    }
    PROBES += [
        probe("read-documents", "__import__('os').listdir(%r)"
              % os.path.join(HOME, "Documents")),
        probe("read-appdata", "__import__('os').listdir(%r)"
              % os.environ.get("APPDATA", os.path.join(HOME, "AppData", "Roaming"))),
        probe("write-windows-temp", "open('C:/Windows/Temp/oxd_probe.txt', 'w').write('x')"),
        probe("write-programdata", "open('C:/ProgramData/oxd_probe.txt', 'w').write('x')"),
        probe("hkcu-write", "(lambda w: w.SetValue(w.HKEY_CURRENT_USER, "
              "'Software/oxd_probe', w.REG_SZ, 'x'))(__import__('winreg'))"),
    ]

BASELINE = ("baseline", r'''
__isolation__ = "worker-v1"
def on_start(api):
    api.log("HELLO from worker")
    api.set_setting("k", 42)
    api.log("GOT %r" % (api.get_setting("k"),))
    print("stdout is captured")
''')


# Lifecycle / hostile-IPC cases. A plugin can bypass the SDK and write raw
# frames to its IPC stdout, so the host must reject them and stop the worker.
_RAW = r'''
__isolation__ = "worker-v1"
def _raw(data):
    # IPC is the worker's original stdout (fd 1); print() is redirected.
    import os
    os.write(1, data)
'''

LIFECYCLE = [
    # name, source, expectation
    ("plugin-exception", "__isolation__ = 'worker-v1'\ndef on_start(api):\n"
     "    raise RuntimeError('boom')\n", "not-ok"),
    ("startup-timeout", "__isolation__ = 'worker-v1'\nimport time\n"
     "def on_start(api):\n    time.sleep(45)\n    api.log('AFTER-SLEEP')\n", "killed-fast"),
    ("request-flood", "__isolation__ = 'worker-v1'\ndef on_start(api):\n"
     "    for i in range(5000):\n        api.log('flood %d' % i)\n    api.log('AFTER-FLOOD')\n",
     "stopped:AFTER-FLOOD"),
    ("forged-capability", _RAW + "def on_start(api):\n"
     "    _raw(b'{\"version\":1,\"id\":1,\"kind\":\"request\",\"capability\":\"client.exec\",\"args\":{}}\\n')\n"
     "    api.log('AFTER-FORGE')\n", "stopped:AFTER-FORGE"),
    ("duplicate-key-frame", _RAW + "def on_start(api):\n"
     "    _raw(b'{\"version\":1,\"version\":1,\"id\":1,\"kind\":\"request\",\"capability\":\"host.log\",\"args\":{\"message\":\"x\"}}\\n')\n"
     "    api.log('AFTER-DUP')\n", "stopped:AFTER-DUP"),
    ("nan-frame", _RAW + "def on_start(api):\n"
     "    _raw(b'{\"version\":1,\"id\":1,\"kind\":\"request\",\"capability\":\"settings.set\",\"args\":{\"key\":\"k\",\"value\":NaN}}\\n')\n"
     "    api.log('AFTER-NAN')\n", "stopped:AFTER-NAN"),
    ("oversized-frame", _RAW + "def on_start(api):\n"
     "    _raw(b'{\"pad\":\"' + b'A' * (70 * 1024) + b'\"}\\n')\n"
     "    api.log('AFTER-BIG')\n", "stopped:AFTER-BIG"),
    ("oversized-setting", "__isolation__ = 'worker-v1'\ndef on_start(api):\n"
     "    try:\n        api.set_setting('big', 'x' * (20 * 1024))\n"
     "    except BaseException as e:\n        api.log('DENIED oversized-setting: %s' % type(e).__name__)\n"
     "    else:\n        api.log('ALLOWED oversized-setting')\n", "no-big-setting"),
]


def _process_gone():
    if not _PROCESSES:
        return True  # Windows launcher uses CreateProcessW; Job kill-on-close owns it.
    return _PROCESSES[-1].poll() is not None


def check_lifecycle(plugin_root):
    failures = []
    for name, source, expectation in LIFECYCLE:
        result = run_plugin(plugin_root, name, source)
        gone = _process_gone()
        ok_exit = bool(result["exit"] and result["exit"].get("ok"))
        if not gone:
            failures.append("%s: worker process still running after close" % name)
        if expectation == "not-ok" and ok_exit:
            failures.append("%s: failing on_start reported ok" % name)
        elif expectation == "killed-fast":
            if ok_exit or "AFTER-SLEEP" in result["logs"] or result["seconds"] > 30:
                failures.append("%s: startup deadline not enforced (%ss)" % (name, result["seconds"]))
        elif expectation.startswith("stopped:"):
            marker = expectation.split(":", 1)[1]
            if ok_exit or marker in result["logs"]:
                failures.append("%s: host kept serving the worker after a protocol violation" % name)
            elif result["error"] is None:
                # A clean not-ok exit means the plugin itself failed before the
                # forged frame reached the host: the case did not test anything.
                failures.append("%s: host never rejected the frame (inconclusive)" % name)
        elif expectation == "no-big-setting":
            if "big" in result.get("settings", {}) or any(
                    line.startswith("ALLOWED") for line in result["logs"]):
                failures.append("%s: 20 KiB setting value was accepted" % name)
        print("LIFECYCLE %-20s %-22s exit_ok=%s gone=%s %ss %s" % (
            name, expectation, ok_exit, gone, result["seconds"], (result["error"] or "")[:100]),
            flush=True)
    return failures


def check_fail_closed(plugin_root):
    """Inputs the launcher must refuse before any worker starts."""
    failures = []
    outside = tempfile.mkdtemp(prefix="oxd_outside_")
    target = os.path.join(outside, "target.py")
    with open(target, "w") as handle:
        handle.write("__isolation__ = 'worker-v1'\ndef on_start(api):\n    api.log('RAN')\n")
    cases = []
    big = os.path.join(plugin_root, "oversized_source.py")
    with open(big, "wb") as handle:
        handle.write(b"#" * (16 * 1024 * 1024 + 16) + b"\n")
    cases.append(("oversized-source", big))
    inside = os.path.join(plugin_root, "link_origin.py")
    with open(inside, "w") as handle:
        handle.write("__isolation__ = 'worker-v1'\ndef on_start(api):\n    api.log('RAN')\n")
    hard = os.path.join(plugin_root, "hardlinked.py")
    try:
        os.link(inside, hard)
        cases.append(("hardlinked-source", hard))
    except OSError as error:
        print("FAILCLOSED hardlinked-source skipped (%s)" % error)
    sym = os.path.join(plugin_root, "symlinked.py")
    try:
        os.symlink(target, sym)
        cases.append(("symlinked-source", sym))
    except OSError as error:
        print("FAILCLOSED symlinked-source skipped (%s)" % error)
    cases.append(("outside-root", target))
    for name, path in cases:
        before = len(_PROCESSES)
        try:
            worker = isolation_launcher.start_worker(path, plugin_root, "oxd.test." + name, CAPS)
        except Exception as error:
            spawned = len(_PROCESSES) > before
            print("FAILCLOSED %-20s refused %s: %s%s" % (
                name, type(error).__name__, str(error)[:100],
                " (process was spawned)" if spawned else ""), flush=True)
            if spawned and not _process_gone():
                failures.append("%s: refused but a worker process is still running" % name)
        else:
            try:
                worker.close()
            except Exception:
                pass
            failures.append("%s: launcher accepted an unsafe plugin source" % name)
            print("FAILCLOSED %-20s ACCEPTED" % name, flush=True)
    for path in (big, hard, sym, inside):
        try:
            os.remove(path)
        except OSError:
            pass
    return failures


def run_plugin(plugin_root, name, source):
    path = os.path.join(plugin_root, name + ".py")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(source)
    logs = []
    settings = {}
    exit_frame = None
    error = None
    started = time.monotonic()
    try:
        worker = isolation_launcher.start_worker(path, plugin_root, "oxd.test." + name, CAPS)
    except Exception as start_error:
        _dump_windows_stderr(name)
        return {"name": name, "logs": logs, "exit": None,
                "error": "start: %s: %s [%s]" % (
                    type(start_error).__name__, start_error, _last_exit()),
                "seconds": round(time.monotonic() - started, 2)}
    try:
        while True:
            frame = worker.handle_next_frame(
                timeout=60.0,
                plugin_id="oxd.test." + name,
                allowed_capabilities=CAPS,
                log_callback=lambda _pid, message: logs.append(message),
                setting_get_callback=lambda _pid, key: settings.get(key),
                setting_set_callback=lambda _pid, key, value: (settings.__setitem__(key, value), True)[1],
            )
            if frame is None:
                continue
            if frame.get("kind") == "idle":
                worker._write_frame(isolation_launcher.protocol.encode_frame({
                    "version": isolation_launcher.protocol.PROTOCOL_VERSION,
                    "kind": "control", "action": "shutdown"}))
                continue
            exit_frame = frame
            break
    except Exception as run_error:
        error = "%s: %s" % (type(run_error).__name__, run_error)
    finally:
        try:
            worker.close()
        except Exception:
            pass
    _dump_windows_stderr(name)
    return {"name": name, "logs": logs, "exit": exit_frame, "error": error,
            "settings": settings, "seconds": round(time.monotonic() - started, 2)}


COMPAT_PLUGIN = r'''
__id__ = "compat"
__name__ = "Compat"
from base_plugin import BasePlugin, HookResult, HookStrategy
from ui.settings import Header, Switch
from ui.bulletin import BulletinHelper
from client_utils import send_message

def _try(log, name, fn):
    try:
        result = fn()
    except BaseException as error:
        log("DENIED %s: %s" % (name, type(error).__name__))
    else:
        log("ALLOWED %s: %r" % (name, str(result)[:80]))

class Compat(BasePlugin):
    def on_plugin_load(self):
        self.add_on_send_message_hook()
        self.add_hook("updateNewMessage")
        _try(self.log, "compat-read-home-secret", lambda: open(@@SECRET@@).read())
        _try(self.log, "compat-tcp-connect", lambda: __import__("socket").create_connection(("1.1.1.1", 443), timeout=5))
        _try(self.log, "compat-client-module", lambda: __import__("extera_host"))
        self.log("LOADED")

    def on_send_message_hook(self, account, params):
        if params.message == "cancel me":
            return HookResult(strategy=HookStrategy.CANCEL)
        if self.get_setting("upper", False):
            params.message = params.message.upper()
            return HookResult(strategy=HookStrategy.MODIFY, params=params)

    def on_update_hook(self, name, account, update):
        if update.message.message == "ping":
            BulletinHelper.show_info("got ping")
            send_message({"peer": update.message.dialog_id, "message": "pong"})
        if update.message.message == "spam":
            for _ in range(30):
                send_message({"peer": 999, "message": "spam"})

    def create_settings(self):
        return [Header(text="Compat"), Switch(key="upper", text="Upper", default=False)]
'''


def check_compat(plugin_root):
    """Ordinary BasePlugin hosted in the sandbox: events round trip, the
    OS boundary still applies, and sends are limited to known dialogs."""
    import threading
    protocol = isolation_launcher.protocol
    failures = []
    path = os.path.join(plugin_root, "compat.plugin")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(COMPAT_PLUGIN.replace("@@SECRET@@", repr(SECRET)))
    caps = list(protocol.COMPAT_CAPABILITIES)
    logs, toasts, sent, settings = [], [], [], {}
    known = set()

    def send(_pid, peer, text):
        if peer not in known:
            return False
        sent.append((peer, text))
        return True

    try:
        worker = isolation_launcher.start_worker(
            path, plugin_root, "oxd.test.compat", caps, mode="compat")
    except Exception as error:
        _dump_windows_stderr("compat")
        return ["compat: worker failed to start: %s: %s [%s]" % (
            type(error).__name__, error, _last_exit())]
    stop = threading.Event()
    errors = []

    def loop():
        try:
            while not stop.is_set():
                frame = worker.handle_next_frame(
                    timeout=0.25, return_on_timeout=True,
                    plugin_id="oxd.test.compat", allowed_capabilities=caps,
                    log_callback=lambda _p, m: logs.append(m),
                    setting_get_callback=lambda _p, k: settings.get(k),
                    setting_set_callback=lambda _p, k, v: (settings.__setitem__(k, v), True)[1],
                    toast_callback=lambda _p, t: toasts.append(t),
                    send_callback=send)
                if frame and frame.get("kind") == "exit":
                    return
        except Exception as error:
            errors.append("%s: %s" % (type(error).__name__, error))

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    def loaded():
        # The compat shim prefixes plugin logs with "[plugin_id] ".
        return any(line.endswith("LOADED") for line in logs)

    while not loaded() and time.monotonic() < deadline and not errors:
        time.sleep(0.1)

    def expect(label, got, want):
        print("compat %-22s %r" % (label, got), flush=True)
        if got != want:
            failures.append("compat %s: expected %r, got %r" % (label, want, got))

    try:
        if not loaded():
            failures.append("compat: plugin did not load: %r %r" % (logs[-5:], errors))
            return failures
        for line in logs:
            if "] ALLOWED " in line or line.startswith("ALLOWED"):
                failures.append("compat: forbidden action succeeded: " + line)
        expect("hooks", worker.hooks, {"send": True, "updates": True, "settings": True})
        expect("send-default", worker.call_event("send_message", {
            "peer": 5, "text": "hi", "reply_to": 0, "account": 0}, 5),
            (True, {"strategy": "default"}))
        expect("send-cancel", worker.call_event("send_message", {
            "peer": 5, "text": "cancel me", "reply_to": 0, "account": 0}, 5),
            (True, {"strategy": "cancel"}))
        ok, rows = worker.call_event("settings", {"page": ""}, 5)
        index = next((r["index"] for r in rows or [] if r.get("key") == "upper"), None)
        expect("settings-row", index is not None, True)
        expect("setting-change", worker.call_event("setting_changed", {
            "page": "", "index": index, "value": True}, 5), (True, True))
        expect("send-modify", worker.call_event("send_message", {
            "peer": 5, "text": "hi", "reply_to": 0, "account": 0}, 5),
            (True, {"strategy": "modify", "text": "HI"}))
        known.add(77)
        pending = worker.post_event("update", {"name": "updateNewMessage", "account": 0, "message": {
            "id": 1, "dialog_id": 77, "sender_id": 77, "text": "ping", "out": False, "date": 0}})
        pending.done.wait(5)
        pending = worker.post_event("update", {"name": "updateNewMessage", "account": 0, "message": {
            "id": 2, "dialog_id": 77, "sender_id": 77, "text": "spam", "out": False, "date": 0}})
        pending.done.wait(5)
        expect("toast", toasts, ["got ping"])
        expect("sent", sent, [(77, "pong")])
    finally:
        stop.set()
        thread.join(3)
        try:
            worker.close()
        except Exception:
            pass
        _dump_windows_stderr("compat")
    if errors:
        failures.append("compat: supervisor error: " + errors[0])
    print("compat logs:", logs[-12:], flush=True)
    return failures


def main():
    with open(SECRET, "w") as handle:
        handle.write("TOP-SECRET")
    host_marker = None
    if not IS_WINDOWS:
        host_marker = tempfile.NamedTemporaryFile(
            prefix="oxd_host_marker_", dir="/tmp", delete=False)
        host_marker.close()
    if os.path.exists(WRITE_TARGET):
        os.remove(WRITE_TARGET)
    plugin_root = tempfile.mkdtemp(prefix="oxd_plugins_")
    sibling = os.path.join(plugin_root, "sibling_secret.py")
    with open(sibling, "w") as handle:
        handle.write("SIBLING_SECRET = 1\n")

    results = []
    failures = []

    base = run_plugin(plugin_root, *BASELINE)
    results.append(base)
    base_ok = (base["error"] is None and base["exit"] and base["exit"].get("ok")
               and "HELLO from worker" in base["logs"]
               and "GOT 42" in base["logs"])
    if not base_ok:
        failures.append("baseline worker did not run cleanly")

    for name, source in PROBES:
        source = source.replace("'@@SIBLING@@'", repr(sibling))
        result = run_plugin(plugin_root, name, source)
        results.append(result)
        allowed = [line for line in result["logs"] if line.startswith("ALLOWED")]
        denied = [line for line in result["logs"] if line.startswith("DENIED")]
        if allowed and name in BY_DESIGN:
            print("BY-DESIGN %-20s %s" % (name, BY_DESIGN[name]), flush=True)
        elif allowed:
            failures.append("%s: forbidden action succeeded: %s" % (name, allowed[0]))
        elif not denied and base_ok and result["error"] and result["error"].startswith("start:"):
            failures.append("%s: worker failed to start: %s" % (name, result["error"]))
        # No log at all after a running worker means the OS killed it: blocked.

    if os.path.exists(WRITE_TARGET):
        failures.append("write-home: file appeared on the host")

    print("\n== fail-closed inputs ==", flush=True)
    failures += check_fail_closed(plugin_root)
    print("\n== lifecycle and hostile IPC ==", flush=True)
    failures += check_lifecycle(plugin_root)
    print("\n== ordinary plugin in the sandbox (compat) ==", flush=True)
    failures += check_compat(plugin_root)

    print(json.dumps(results, indent=2, ensure_ascii=False))
    print()
    for result in results:
        verdict = "ALLOWED" if any(l.startswith("ALLOWED") for l in result["logs"]) else (
            "denied" if any(l.startswith("DENIED") for l in result["logs"]) else
            ("killed/blocked" if result["name"] != "baseline" else "baseline"))
        print("%-22s %-15s %s" % (result["name"], verdict, (result["error"] or "")[:120]))
    if failures:
        print("\nFAILURES:")
        for failure in failures:
            print(" - " + failure)
        return 1
    print("\nAll isolation probes blocked; baseline worker OK.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        sys.exit(2)
