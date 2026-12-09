"""Fail-closed OS launcher and supervisor for the isolated plugin worker.

Its child protocol is limited to isolation_protocol.py; do not replace it
with extera_host.Call().
"""

try:
    import fcntl
except ImportError:  # The Linux launcher needs fcntl; Windows uses its native backend.
    fcntl = None
import os
import platform
import queue
import re
import select
import signal
import shutil
import stat
import subprocess
import threading
import time

import isolation_protocol as protocol


_PLUGIN_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_SYSTEM_MOUNTS = ("/usr", "/lib", "/lib64", "/bin")
_HOST_NAMESPACES = ("net", "pid", "mnt", "user")
_MAX_PLUGIN_SOURCE = 16 * 1024 * 1024
_MAX_WORKER_REQUESTS = 4096
_MAX_WORKER_RUNTIME = 180.0
_MAX_WORKER_STARTUP = 15.0


class IsolationUnavailable(RuntimeError):
    pass


def _signal_worker_group(process, sig):
    if os.name == "nt" and hasattr(process, "terminate"):
        process.terminate()
        return
    try:
        os.killpg(process.pid, sig)
    except ProcessLookupError:
        return
    except OSError:
        if process.poll() is None:
            if sig == signal.SIGTERM:
                process.terminate()
            else:
                process.kill()


class WorkerProcess:
    """Owns the worker process and bounded IPC stream."""

    def __init__(self, process, deadline):
        self.process = process
        self._deadline = deadline
        self._requests_handled = 0
        self._startup_deadline = time.monotonic() + _MAX_WORKER_STARTUP
        self._read_buffer = bytearray()
        self._io_lock = threading.RLock()
        self._idle = False
        self._closed = False
        self._windows_incoming = None
        self._windows_reader_stop = None
        if os.name == "nt":
            self._windows_incoming = queue.Queue(maxsize=32)
            self._windows_reader_stop = threading.Event()
            threading.Thread(
                target=self._pump_windows_stdout,
                name="oxd-worker-ipc-reader",
                daemon=True,
            ).start()

    def _pump_windows_stdout(self):
        """Drain the blocking Windows pipe into a bounded queue."""
        while True:
            try:
                chunk = self.process.stdout.read(8192)
            except (OSError, ValueError):
                chunk = b""
            while not self._windows_reader_stop.is_set():
                try:
                    self._windows_incoming.put(chunk if chunk else None, timeout=0.1)
                    break
                except queue.Full:
                    continue
            if self._windows_reader_stop.is_set():
                return
            if not chunk:
                return

    def _read_frame(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            newline = self._read_buffer.find(b"\n")
            if newline >= 0:
                raw = bytes(self._read_buffer[:newline + 1])
                del self._read_buffer[:newline + 1]
                return raw
            if len(self._read_buffer) > protocol.MAX_FRAME_BYTES:
                raise IsolationUnavailable("plugin worker exceeded the IPC frame limit")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            if self._windows_incoming is not None:
                try:
                    chunk = self._windows_incoming.get(timeout=remaining)
                except queue.Empty:
                    return None
                if chunk is None:
                    raise IsolationUnavailable("plugin worker closed IPC unexpectedly")
                self._read_buffer.extend(chunk)
                continue
            descriptor = self.process.stdout.fileno()
            ready, _, _ = select.select([descriptor], [], [], remaining)
            if not ready:
                return None
            try:
                chunk = os.read(descriptor, min(8192, protocol.MAX_FRAME_BYTES + 2 - len(self._read_buffer)))
            except BlockingIOError:
                continue
            if not chunk:
                raise IsolationUnavailable("plugin worker closed IPC unexpectedly")
            self._read_buffer.extend(chunk)

    def _write_frame(self, frame, timeout=1.0):
        if os.name == "nt":
            finished = threading.Event()
            errors = []

            def write_windows_pipe():
                try:
                    view = memoryview(frame)
                    while view:
                        written = self.process.stdin.write(view)
                        if not written:
                            raise OSError("worker input pipe closed")
                        view = view[written:]
                    self.process.stdin.flush()
                except Exception as error:
                    errors.append(error)
                finally:
                    finished.set()

            threading.Thread(
                target=write_windows_pipe,
                name="oxd-worker-ipc-writer",
                daemon=True,
            ).start()
            if not finished.wait(timeout):
                raise IsolationUnavailable("plugin worker IPC write timed out")
            if errors:
                raise IsolationUnavailable("plugin worker IPC closed during write") from errors[0]
            return
        descriptor = self.process.stdin.fileno()
        view = memoryview(frame)
        deadline = time.monotonic() + timeout
        while view:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise IsolationUnavailable("plugin worker IPC write timed out")
            _, ready, _ = select.select([], [descriptor], [], remaining)
            if not ready:
                raise IsolationUnavailable("plugin worker IPC write timed out")
            try:
                written = os.write(descriptor, view)
            except BlockingIOError:
                continue
            if written <= 0:
                raise IsolationUnavailable("plugin worker IPC closed during write")
            view = view[written:]

    def close(self, timeout=2.0):
        with self._io_lock:
            if self._closed:
                return
            self._closed = True
            if self.process.poll() is None and self._idle:
                try:
                    self._write_frame(protocol.encode_frame({
                        "version": protocol.PROTOCOL_VERSION,
                        "kind": "control",
                        "action": "shutdown",
                    }), timeout=min(timeout, 0.5))
                    response = self._read_frame(min(timeout, 0.5))
                    if response is not None:
                        message = protocol.decode_frame(response)
                        if message != {
                            "version": protocol.PROTOCOL_VERSION,
                            "kind": "exit",
                            "ok": True,
                        }:
                            raise IsolationUnavailable("invalid worker shutdown response")
                except (OSError, IsolationUnavailable, protocol.ProtocolError):
                    pass
            try:
                if self.process.poll() is None:
                    _signal_worker_group(self.process, signal.SIGTERM)
                    try:
                        self.process.wait(timeout=timeout)
                    except subprocess.TimeoutExpired:
                        if os.name == "nt":
                            self.process.terminate()
                        else:
                            _signal_worker_group(self.process, signal.SIGKILL)
                        self.process.wait()
            finally:
                if self._windows_reader_stop is not None:
                    self._windows_reader_stop.set()
                for stream in (self.process.stdin, self.process.stdout):
                    try:
                        stream.close()
                    except OSError:
                        pass
                close_resources = getattr(self.process, "close", None)
                if close_resources is not None:
                    close_resources()

    def handle_next_frame(
        self, *, timeout=10.0, plugin_id, allowed_capabilities,
        log_callback, setting_get_callback, setting_set_callback,
        return_on_timeout=False,
    ):
        with self._io_lock:
            if self._closed:
                raise IsolationUnavailable("plugin worker is already closed")
            return self._handle_next_frame_locked(
                timeout=timeout,
                plugin_id=plugin_id,
                allowed_capabilities=allowed_capabilities,
                log_callback=log_callback,
                setting_get_callback=setting_get_callback,
                setting_set_callback=setting_set_callback,
                return_on_timeout=return_on_timeout,
            )

    def _handle_next_frame_locked(
        self, *, timeout, plugin_id, allowed_capabilities,
        log_callback, setting_get_callback, setting_set_callback,
        return_on_timeout,
    ):
        """Handle one bounded worker request or return its exit frame."""
        remaining = self._deadline - time.monotonic()
        if remaining <= 0 or self._requests_handled >= _MAX_WORKER_REQUESTS:
            self.close()
            raise IsolationUnavailable("plugin worker exceeded its runtime/request limit")
        if not self._idle and time.monotonic() >= self._startup_deadline:
            self.close()
            raise IsolationUnavailable("plugin worker startup exceeded its time limit")
        read_timeout = min(timeout, remaining)
        if not self._idle:
            # Never block past the on_start deadline: a plugin that sleeps in
            # on_start must be torn down at the limit, not when it next writes.
            read_timeout = min(read_timeout, max(0.0, self._startup_deadline - time.monotonic()))
        with self._io_lock:
            try:
                raw = self._read_frame(read_timeout)
            except (OSError, IsolationUnavailable) as error:
                self.close()
                raise IsolationUnavailable("plugin worker IPC read failed") from error
            if raw is None:
                if self._read_buffer:
                    self._idle = False
                if not self._idle and time.monotonic() >= self._startup_deadline:
                    self.close()
                    raise IsolationUnavailable("plugin worker startup exceeded its time limit")
                if return_on_timeout:
                    return None
                self.close()
                raise IsolationUnavailable("plugin worker IPC timed out")
        try:
            message = protocol.decode_frame(raw)
        except protocol.ProtocolError as error:
            self.close()
            raise IsolationUnavailable("plugin worker sent a malformed IPC frame") from error
        if message.get("kind") == "exit":
            if (
                set(message) != {"version", "kind", "ok"}
                or message.get("version") != protocol.PROTOCOL_VERSION
                or isinstance(message.get("version"), bool)
                or not isinstance(message.get("ok"), bool)
            ):
                self.close()
                raise IsolationUnavailable("invalid plugin worker exit frame")
            return message
        if message == {"version": protocol.PROTOCOL_VERSION, "kind": "idle"}:
            self._idle = True
            return message
        self._idle = False
        self._requests_handled += 1
        try:
            response = protocol.dispatch_capability(
                raw,
                plugin_id=plugin_id,
                allowed_capabilities=allowed_capabilities,
                log_callback=log_callback,
                setting_get_callback=setting_get_callback,
                setting_set_callback=setting_set_callback,
            )
        except protocol.ProtocolError as error:
            self.close()
            raise IsolationUnavailable("plugin worker sent an invalid capability request") from error
        with self._io_lock:
            try:
                self._write_frame(response)
            except (OSError, IsolationUnavailable) as error:
                self.close()
                raise IsolationUnavailable("plugin worker IPC write failed") from error
        return None


def _read_plugin_snapshot(path, plugin_root):
    if os.name == "nt":
        import isolation_windows_launcher
        return isolation_windows_launcher.read_plugin_snapshot(
            path, plugin_root, _MAX_PLUGIN_SOURCE)
    source = os.path.abspath(os.fspath(path))
    root = os.path.abspath(os.fspath(plugin_root))
    try:
        if os.path.commonpath((root, source)) != root:
            raise IsolationUnavailable("plugin is outside the broker-approved plugin root")
    except ValueError as error:
        raise IsolationUnavailable("plugin path is outside the broker-approved root") from error
    if not source.lower().endswith(".py"):
        raise IsolationUnavailable("isolated API v1 accepts only a .py entry point")
    required_flags = ("O_NOFOLLOW", "O_DIRECTORY")
    if any(not hasattr(os, flag) for flag in required_flags):
        raise IsolationUnavailable("safe plugin snapshot is unavailable on this platform")
    directory = None
    try:
        relative = os.path.relpath(source, root)
        parts = relative.split(os.sep)
        if not relative or relative == "." or any(part in ("", ".", "..") for part in parts):
            raise IsolationUnavailable("invalid plugin path below approved root")
        # Open every component from the filesystem root with dirfd-relative
        # O_NOFOLLOW. Applying O_NOFOLLOW only to ``root`` protects its final
        # component, but leaves parent components vulnerable to symlink
        # replacement between the lexical containment check and open().
        directory = os.open(os.path.sep, os.O_RDONLY | os.O_DIRECTORY)
        for component in root.split(os.path.sep):
            if not component:
                continue
            child = os.open(
                component,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=directory,
            )
            os.close(directory)
            directory = child
    except OSError as error:
        if directory is not None:
            os.close(directory)
        raise IsolationUnavailable("approved plugin root cannot be opened safely") from error
    try:
        for component in parts[:-1]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        # A plugin entry point can be replaced with a FIFO or another special
        # file between manager operations. Opening a FIFO read-only can block
        # the client before fstat() gets a chance to reject it. O_NONBLOCK is
        # ignored for regular files and keeps the snapshot step fail-fast for
        # special files.
        descriptor = os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=directory,
        )
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_size > _MAX_PLUGIN_SOURCE):
                raise IsolationUnavailable(
                    "plugin source is not a singly-linked bounded regular file")
            chunks = []
            remaining = _MAX_PLUGIN_SOURCE + 1
            while remaining:
                chunk = os.read(descriptor, min(1024 * 1024, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            content = b"".join(chunks)
            if len(content) > _MAX_PLUGIN_SOURCE:
                raise IsolationUnavailable("plugin source exceeds size limit")
            return content
        finally:
            os.close(descriptor)
    finally:
        os.close(directory)


def _append_directory_bind(args, host_path, target):
    if os.path.isdir(host_path):
        args.extend(("--dir", target, "--ro-bind", host_path, target))


def _app_runtime_path(app_dir, relative, *, required=False):
    candidate = os.path.join(app_dir, relative)
    resolved = os.path.realpath(candidate)
    try:
        inside_app = os.path.commonpath((app_dir, resolved)) == app_dir
    except ValueError:
        inside_app = False
    if not inside_app:
        raise IsolationUnavailable("packaged runtime path escapes the application directory")
    if required and not os.path.isdir(resolved):
        raise IsolationUnavailable("packaged worker runtime is incomplete")
    return resolved


def _linux_command(plugin_fd, app_executable, app_dir, runtime_dir,
                   python_home, app_lib, bwrap, host_ns_ids):
    args = [
        bwrap,
        "--die-with-parent",
        "--new-session",
        "--unshare-all",
        "--unshare-user",
        "--unshare-net",
        "--unshare-pid",
        "--disable-userns",
        "--assert-userns-disabled",
        "--cap-drop", "ALL",
        "--size", str(256 * 1024 * 1024),
        "--tmpfs", "/",
        "--dir", "/proc",
        "--proc", "/proc",
        "--dev", "/dev",
        "--dir", "/tmp",
        "--size", str(64 * 1024 * 1024),
        "--tmpfs", "/tmp",
        "--dir", "/runtime",
        "--ro-bind", app_executable, "/runtime/oxd-plugin-worker",
    ]
    _append_directory_bind(args, app_lib, "/runtime/lib")
    _append_directory_bind(args, runtime_dir, "/runtime/python")
    _append_directory_bind(args, python_home, "/runtime/python311")
    for path in _SYSTEM_MOUNTS:
        _append_directory_bind(args, path, path)
    args.extend(("--dir", "/plugin", "--ro-bind-data", str(plugin_fd), "/plugin/main.py"))
    args.extend((
        "--clearenv",
        # The worker compares its own namespaces against these identities.
        # Host /proc/<pid>/ns handles cannot be bind-mounted: bwrap resolves
        # bind sources after entering the new user namespace, where the
        # broker's /proc entries are no longer accessible.
        "--setenv", "OXD_HOST_NS_IDS", host_ns_ids,
        "--setenv", "PATH", "/usr/bin:/bin",
        "--setenv", "HOME", "/tmp",
        "--setenv", "TMPDIR", "/tmp",
        "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
        "--setenv", "LD_LIBRARY_PATH", "/runtime/lib:/usr/lib:/lib:/lib64",
        "--remount-ro", "/",
        "--chdir", "/tmp",
        "/runtime/oxd-plugin-worker",
        "--oxd-isolated-plugin-worker",
    ))
    return args


def _start_windows_worker(plugin_path, plugin_root, plugin_id, capabilities, cancel_event):
    import isolation_windows_launcher

    snapshot = _read_plugin_snapshot(plugin_path, plugin_root)
    process = isolation_windows_launcher.launch(os.sys.executable, snapshot)
    try:
        worker = WorkerProcess(process, time.monotonic() + _MAX_WORKER_RUNTIME)
    except Exception:
        process.terminate()
        try:
            process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait()
        process.close()
        raise
    try:
        worker._write_frame(protocol.encode_frame({
            "version": protocol.PROTOCOL_VERSION,
            "kind": "init",
            "plugin_id": plugin_id,
            "capabilities": capabilities,
        }))
        ready_deadline = time.monotonic() + 5.0
        raw_ready = None
        while raw_ready is None and time.monotonic() < ready_deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise IsolationUnavailable("plugin worker startup was cancelled")
            try:
                raw_ready = worker._read_frame(min(0.1, ready_deadline - time.monotonic()))
            except IsolationUnavailable:
                exit_code = process.poll()
                settle = time.monotonic() + 1.0
                while exit_code is None and time.monotonic() < settle:
                    time.sleep(0.05)
                    exit_code = process.poll()
                if exit_code is None:
                    raise
                raise IsolationUnavailable(
                    "plugin worker exited during startup (code 0x%08X)" % (exit_code & 0xFFFFFFFF))
        if raw_ready is None:
            exit_code = process.poll()
            if exit_code is not None:
                raise IsolationUnavailable(
                    "plugin worker exited during startup (code %d)" % exit_code)
            raise IsolationUnavailable("plugin worker did not become ready")
        ready_message = protocol.decode_frame(raw_ready)
        if (
            set(ready_message) != {"version", "kind", "plugin_id", "capabilities"}
            or ready_message.get("version") != protocol.PROTOCOL_VERSION
            or isinstance(ready_message.get("version"), bool)
            or ready_message.get("kind") != "ready"
            or ready_message.get("plugin_id") != plugin_id
            or ready_message.get("capabilities") != capabilities
        ):
            raise IsolationUnavailable("plugin worker returned an invalid ready handshake")
        if cancel_event is not None and cancel_event.is_set():
            raise IsolationUnavailable("plugin worker startup was cancelled")
        worker._write_frame(protocol.encode_frame({
            "version": protocol.PROTOCOL_VERSION,
            "kind": "control",
            "action": "start",
        }))
        return worker
    except Exception:
        worker.close()
        raise


def start_worker(plugin_path, plugin_root, plugin_id, capabilities=(), cancel_event=None):
    """Start one Python entry point inside an OS-restricted worker.

    The returned process speaks bounded JSON-lines over its private IPC pipes.
    The caller must broker every frame through dispatch_capability(), scoped
    to this plugin, and terminate the owned process/Job on malformed frames or
    timeout. Runtime support is gated separately by the plugin manager.
    """
    if not sys_platform_linux() and os.name != "nt":
        raise IsolationUnavailable("OS-level plugin worker is not enabled on this platform")
    if not isinstance(plugin_id, str) or not _PLUGIN_ID.fullmatch(plugin_id):
        raise IsolationUnavailable("invalid plugin id")
    capabilities = list(capabilities)
    if len(capabilities) != len(set(capabilities)) or any(
        value not in protocol.CAPABILITIES for value in capabilities
    ):
        raise IsolationUnavailable("unsupported or duplicate capability grant")
    if os.name == "nt":
        return _start_windows_worker(
            plugin_path, plugin_root, plugin_id, capabilities, cancel_event)
    if os.geteuid() == 0:
        raise IsolationUnavailable("isolated plugin workers must not run as root")

    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise IsolationUnavailable("bubblewrap is not installed")
    bwrap = os.path.realpath(bwrap)
    if not os.path.isfile(bwrap) or not os.access(bwrap, os.X_OK):
        raise IsolationUnavailable("bubblewrap executable is unavailable")
    bwrap_info = os.stat(bwrap)
    if bwrap_info.st_uid != 0 or bwrap_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise IsolationUnavailable("bubblewrap is not a trusted system executable")
    directory = os.path.dirname(bwrap)
    while True:
        info = os.stat(directory)
        if info.st_uid != 0 or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise IsolationUnavailable("bubblewrap path has an untrusted parent directory")
        if directory == os.path.dirname(directory):
            break
        directory = os.path.dirname(directory)

    executable = os.path.realpath(os.sys.executable or "")
    app_dir = os.path.dirname(executable)
    runtime_dir = _app_runtime_path(app_dir, "python", required=True)
    python_home = _app_runtime_path(app_dir, "python311", required=True)
    app_lib = _app_runtime_path(app_dir, "lib")
    if (not executable or not os.path.isfile(executable)
            or not os.path.isdir(os.path.join(python_home, "lib"))):
        raise IsolationUnavailable("packaged worker runtime is incomplete")
    # Compare the worker against the broker's own (host) namespaces. PID 1's
    # handles are owned by root and unreadable to the unprivileged client, so
    # requiring them made the worker unusable on every normal desktop.
    host_ns_ids = []
    for namespace in _HOST_NAMESPACES:
        try:
            info = os.stat("/proc/self/ns/" + namespace)
        except OSError as error:
            raise IsolationUnavailable(
                "host %s namespace handle is unavailable" % namespace) from error
        host_ns_ids.append("%s:%d:%d" % (namespace, info.st_dev, info.st_ino))
    host_ns_ids = ",".join(host_ns_ids)

    snapshot = _read_plugin_snapshot(plugin_path, plugin_root)
    process = None
    plugin_fd = None
    try:
        if not hasattr(os, "memfd_create"):
            raise IsolationUnavailable("anonymous plugin source staging is unavailable")
        required_memfd_flags = (
            "MFD_CLOEXEC", "MFD_ALLOW_SEALING")
        required_seal_ops = (
            "F_ADD_SEALS", "F_SEAL_WRITE", "F_SEAL_GROW",
            "F_SEAL_SHRINK", "F_SEAL_SEAL")
        if (fcntl is None
                or any(not hasattr(os, name) for name in required_memfd_flags)
                or any(not hasattr(fcntl, name) for name in required_seal_ops)):
            raise IsolationUnavailable("immutable anonymous plugin staging is unavailable")
        plugin_fd = os.memfd_create(
            "oxd-isolated-plugin",
            os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING,
        )
        pending = memoryview(snapshot)
        while pending:
            written = os.write(plugin_fd, pending)
            if written <= 0:
                raise IsolationUnavailable("could not stage plugin source in memory")
            pending = pending[written:]
        os.fchmod(plugin_fd, 0o400)
        fcntl.fcntl(
            plugin_fd,
            fcntl.F_ADD_SEALS,
            fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW
            | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL,
        )
        os.lseek(plugin_fd, 0, os.SEEK_SET)
        command = _linux_command(
            plugin_fd, executable, app_dir, runtime_dir, python_home,
            app_lib, bwrap, host_ns_ids)
        process = subprocess.Popen(
            command,
            # Do not let host/plugin-mutated environment variables such as
            # LD_PRELOAD or BWRAP_* affect bubblewrap before it applies the
            # namespace policy. The sandboxed child gets its own clearenv.
            env={"PATH": "/usr/bin:/bin"},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            close_fds=True,
            pass_fds=(plugin_fd,),
            start_new_session=True,
        )
        os.close(plugin_fd)
        plugin_fd = None
        os.set_blocking(process.stdout.fileno(), False)
        os.set_blocking(process.stdin.fileno(), False)
        init = {
            "version": protocol.PROTOCOL_VERSION,
            "kind": "init",
            "plugin_id": plugin_id,
            "capabilities": capabilities,
        }
        descriptor = process.stdin.fileno()
        frame = memoryview(protocol.encode_frame(init))
        while frame:
            _, writable, _ = select.select([], [descriptor], [], 1.0)
            if not writable:
                raise IsolationUnavailable("plugin worker initialization write timed out")
            written = os.write(descriptor, frame)
            if written <= 0:
                raise IsolationUnavailable("plugin worker initialization pipe closed")
            frame = frame[written:]
        worker = WorkerProcess(
            process, time.monotonic() + _MAX_WORKER_RUNTIME)
        ready_deadline = time.monotonic() + 5.0
        raw_ready = None
        while raw_ready is None and time.monotonic() < ready_deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise IsolationUnavailable("plugin worker startup was cancelled")
            raw_ready = worker._read_frame(min(0.1, ready_deadline - time.monotonic()))
        if raw_ready is None:
            raise IsolationUnavailable("plugin worker did not become ready")
        ready_message = protocol.decode_frame(raw_ready)
        if (
            set(ready_message) != {"version", "kind", "plugin_id", "capabilities"}
            or ready_message.get("version") != protocol.PROTOCOL_VERSION
            or isinstance(ready_message.get("version"), bool)
            or ready_message.get("kind") != "ready"
            or ready_message.get("plugin_id") != plugin_id
            or ready_message.get("capabilities") != capabilities
        ):
            raise IsolationUnavailable("plugin worker returned an invalid ready handshake")
        if cancel_event is not None and cancel_event.is_set():
            raise IsolationUnavailable("plugin worker startup was cancelled")
        worker._write_frame(protocol.encode_frame({
            "version": protocol.PROTOCOL_VERSION,
            "kind": "control",
            "action": "start",
        }))
        return worker
    except Exception:
        if plugin_fd is not None:
            os.close(plugin_fd)
        if process is not None and process.poll() is None:
            _signal_worker_group(process, signal.SIGKILL)
            process.wait()
        if process is not None:
            for stream in (process.stdin, process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
        raise


def sys_platform_linux():
    return (
        os.name == "posix"
        and platform.machine().lower() in ("x86_64", "aarch64")
        and os.path.exists("/proc/self/ns/net")
    )
