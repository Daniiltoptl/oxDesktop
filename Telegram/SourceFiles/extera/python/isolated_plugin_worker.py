"""Worker entry point for the restricted plugin API v1.

Only the client-side launcher may start this module, inside a verified OS
policy. This script provides no containment of its own; direct execution is
not a sandbox. The client must keep isolation disabled until it can launch this
worker with that policy and broker the protocol below.
"""

import importlib.util
import io
import os
import sys
import traceback

import isolation_protocol as protocol
import isolated_plugin_sdk


MAX_CAPABILITIES = protocol.CAPABILITIES
_IPC_STDOUT = sys.stdout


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


class _PluginLogStream(io.TextIOBase):
    def __init__(self, api):
        self._api = api
        self._pending = ""

    def write(self, text):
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
        if self._pending:
            self._api.log(self._pending[:protocol.MAX_LOG_CHARS])
            self._pending = ""


class _Transport:
    def __init__(self, plugin_id, capabilities):
        self.plugin_id = plugin_id
        self.capabilities = frozenset(capabilities)
        self.next_id = 1

    def call(self, capability, args):
        if capability not in self.capabilities:
            raise PermissionError("capability is not granted")
        request_id = self.next_id
        self.next_id += 1
        _write_frame(protocol.validate_request(protocol.decode_frame(
            protocol.request(request_id, capability, args))))
        response = protocol.validate_response(_read_frame(), request_id)
        if not response["ok"]:
            raise PermissionError(response["error"])
        return response["result"]


def _validate_init(message):
    if not isinstance(message, dict) or set(message) != {
        "version", "kind", "plugin_id", "capabilities"
    }:
        raise protocol.ProtocolError("invalid worker initialization")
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
    if any(not isinstance(value, str) or value not in MAX_CAPABILITIES for value in capabilities):
        raise protocol.ProtocolError("unsupported capability grant")
    if len(set(capabilities)) != len(capabilities):
        raise protocol.ProtocolError("duplicate capability grant")
    return plugin_id, capabilities


def _load_plugin(path, api):
    if not os.path.isfile(path) or not path.lower().endswith(".py"):
        raise ValueError("isolated API v1 supports a single .py entry point")
    spec = importlib.util.spec_from_file_location("oxd_isolated_plugin", path)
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


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if len(argv) != 1:
        return 64
    plugin_path = os.path.abspath(argv[0])
    try:
        plugin_id, capabilities = _validate_init(_read_frame())
        transport = _Transport(plugin_id, capabilities)
        isolated_plugin_sdk._install_transport(transport)
        saved_stdout, saved_stderr = sys.stdout, sys.stderr
        sys.stdout = _PluginLogStream(isolated_plugin_sdk.api)
        sys.stderr = sys.stdout
        try:
            _load_plugin(plugin_path, isolated_plugin_sdk.api)
        finally:
            sys.stdout.flush()
            sys.stdout, sys.stderr = saved_stdout, saved_stderr
        _write_frame({
            "version": protocol.PROTOCOL_VERSION,
            "kind": "exit",
            "ok": True,
        })
        return 0
    except BaseException:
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
                "error": "plugin failed",
            })
        except BaseException:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
