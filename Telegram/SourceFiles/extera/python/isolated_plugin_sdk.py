"""Tiny capability client available only to isolated worker plugins."""

import isolation_protocol as _protocol


_transport = None


def _install_transport(transport):
    global _transport
    _transport = transport


def _call(capability, args):
    if _transport is None:
        raise RuntimeError("isolated worker transport is not initialized")
    return _transport.call(capability, args)


class _Api:
    """The deliberately small API exposed to isolated plugins."""

    def log(self, message):
        _call("host.log", {"message": str(message)[:_protocol.MAX_LOG_CHARS]})

    def get_setting(self, key):
        return _call("settings.get", {"key": str(key)})

    def set_setting(self, key, value):
        return _call("settings.set", {"key": str(key), "value": value})


api = _Api()
