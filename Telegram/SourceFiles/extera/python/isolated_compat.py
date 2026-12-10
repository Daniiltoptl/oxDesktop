"""Plugin SDK shim for ordinary plugins running in an isolated worker.

The worker has no `_extera`, client objects or Java bridge. This module
provides the subset of the exteraGram plugin SDK that can be served through
the broker's narrow capabilities (log, settings, toast, plain-text send) so a
plain BasePlugin keeps working unchanged:

  - BasePlugin lifecycle, settings, log/logger
  - on_send_message_hook (default / cancel / modify text)
  - on_update_hook for updateNewMessage
  - create_settings() pages, on_change / on_click callbacks
  - BulletinHelper toasts, android_utils.log / run_on_ui_thread
  - client_utils.send_message / send_text (rate-limited, known dialogs only)

Everything else raises PermissionError with a clear message instead of
silently doing nothing. isolation_classifier decides in advance which
plugins only use this subset; those are isolated automatically.
"""

import importlib.machinery
import importlib.util
import sys
import time
import types


_transport = None
_plugin_id = None
_instance = None
_hooks = {"send": False, "updates": False, "settings": False}
_update_names = set()
_settings_cache = {}


def _call(capability, args):
    if _transport is None:
        raise RuntimeError("isolated worker transport is not initialized")
    return _transport.call(capability, args)


def _log(message):
    text = str(message)
    while text:
        _call("host.log", {"message": text[:4000]})
        text = text[4000:]


def _toast(text):
    text = str(text or "").strip()
    if text:
        _call("ui.toast", {"text": text[:512]})


def _unsupported(name):
    raise PermissionError(
        "%s is not available to isolated plugins (no Java/client access)" % name)


class _Unsupported:
    """Module stand-in: any attribute access names the missing API."""

    def __init__(self, module):
        self._module = module

    def __getattr__(self, item):
        def fail(*_args, **_kwargs):
            _unsupported("%s.%s" % (self._module, item))
        return fail


# base_plugin -----------------------------------------------------------------

class HookStrategy:
    DEFAULT = "DEFAULT"
    CANCEL = "CANCEL"
    MODIFY = "MODIFY"
    MODIFY_FINAL = "MODIFY_FINAL"
    NONE = DEFAULT


class HookResult:
    __slots__ = ("strategy", "request", "response", "update", "updates", "params", "result")

    def __init__(self, strategy=HookStrategy.DEFAULT, request=None, response=None,
                 update=None, updates=None, params=None, result=None):
        self.strategy = strategy
        self.request = request
        self.response = response
        self.update = update
        self.updates = updates
        self.params = params
        self.result = result

    @classmethod
    def cancel(cls):
        return cls(strategy=HookStrategy.CANCEL)

    @classmethod
    def default(cls):
        return cls(strategy=HookStrategy.DEFAULT)

    @classmethod
    def modify(cls, params=None, request=None, response=None, update=None, result=None):
        return cls(strategy=HookStrategy.MODIFY, params=params, request=request,
                   response=response, update=update, result=result)


class AppEvent:
    START = "START"
    STOP = "STOP"
    PAUSE = "PAUSE"
    RESUME = "RESUME"


class MenuItemType:
    MESSAGE_CONTEXT_MENU = "MESSAGE_CONTEXT_MENU"
    DRAWER_MENU = "DRAWER_MENU"
    CHAT_ACTION_MENU = "CHAT_ACTION_MENU"
    PROFILE_ACTION_MENU = "PROFILE_ACTION_MENU"
    MAIN_MENU = "MAIN_MENU"


class MenuItemData:
    def __init__(self, menu_type=None, text="", on_click=None, item_id=None,
                 icon=None, subtext=None, condition=None, priority=0, **_kwargs):
        self.menu_type = menu_type
        self.text = text
        self.on_click = on_click
        self.item_id = item_id
        self.icon = icon
        self.subtext = subtext
        self.condition = condition
        self.priority = priority


class MethodHook:
    def before_hooked_method(self, param):
        pass

    def after_hooked_method(self, param):
        pass


class MethodReplacement:
    def replace_hooked_method(self, param):
        return None


class _Logger:
    def __init__(self, plugin):
        self._plugin = plugin

    def _write(self, level, message, args):
        if args:
            try:
                message = str(message) % args
            except Exception:
                message = "%s %r" % (message, args)
        self._plugin.log("%s: %s" % (level, message))

    def debug(self, message, *args):
        self._write("DEBUG", message, args)

    def info(self, message, *args):
        self._write("INFO", message, args)

    def warning(self, message, *args):
        self._write("WARNING", message, args)

    def error(self, message, *args):
        self._write("ERROR", message, args)

    def exception(self, message, *args):
        import traceback
        self._write("ERROR", "%s\n%s" % (message, traceback.format_exc(limit=6)), args)


class BasePlugin:
    MenuType = MenuItemType
    id = None
    enabled = True
    error_message = None

    def on_plugin_load(self):
        fallback = getattr(self, "on_load", None)
        if callable(fallback) and fallback != self.on_plugin_load:
            return fallback()

    def on_plugin_unload(self):
        fallback = getattr(self, "on_unload", None)
        if callable(fallback) and fallback != self.on_plugin_unload:
            return fallback()

    def on_app_event(self, event_type):
        pass

    def create_settings(self):
        return None

    def on_send_message_hook(self, account, params):
        return None

    def on_update_hook(self, update_name, account, update):
        return None

    def on_updates_hook(self, container_name, account, updates):
        return None

    def pre_request_hook(self, request_name, account, request):
        return None

    def post_request_hook(self, request_name, account, response, error):
        return None

    @property
    def plugin_id(self):
        return _plugin_id

    def log(self, msg):
        _log("[%s] %s" % (_plugin_id, msg))

    @property
    def logger(self):
        if "_oxd_logger" not in self.__dict__:
            self.__dict__["_oxd_logger"] = _Logger(self)
        return self.__dict__["_oxd_logger"]

    def get_setting(self, key, default=None):
        key = str(key)
        if key in _settings_cache:
            value = _settings_cache[key]
        else:
            value = _call("settings.get", {"key": key})
            _settings_cache[key] = value
        return default if value is None else value

    def set_setting(self, key, value, reload_settings=False):
        key = str(key)
        if _call("settings.set", {"key": key, "value": value}):
            _settings_cache[key] = value

    def export_settings(self):
        return dict(_settings_cache)

    def import_settings(self, settings, reload_settings=True):
        for key, value in dict(settings or {}).items():
            self.set_setting(key, value)

    def add_on_send_message_hook(self, priority=0):
        _hooks["send"] = True

    def remove_on_send_message_hook(self):
        _hooks["send"] = False

    def add_hook(self, name, match_substring=False, priority=0):
        name = str(name)
        if name == "on_send_message_hook":
            _hooks["send"] = True
        elif name in ("updateNewMessage", "TL_updateNewMessage"):
            _update_names.add(name)
            _hooks["updates"] = True
        else:
            _unsupported("request hook %r" % name)

    def remove_hook(self, name):
        name = str(name)
        if name == "on_send_message_hook":
            _hooks["send"] = False
        _update_names.discard(name)
        _hooks["updates"] = bool(_update_names)

    def add_menu_item(self, *args, **kwargs):
        _unsupported("add_menu_item")

    def remove_menu_item(self, item_id):
        pass

    def hook_method(self, *args, **kwargs):
        _unsupported("hook_method")

    def hook_all_methods(self, *args, **kwargs):
        _unsupported("hook_all_methods")

    def hook_all_constructors(self, *args, **kwargs):
        _unsupported("hook_all_constructors")


# ui.bulletin / android_utils / client_utils ---------------------------------

class BulletinHelper:
    @staticmethod
    def show_info(message, *args, **kwargs):
        _toast(message)

    show_success = show_info
    show_error = show_info
    show_simple = show_info
    show_two_line = staticmethod(
        lambda title, subtitle=None, *args, **kwargs: _toast(
            "%s\n%s" % (title, subtitle) if subtitle else title))

    @staticmethod
    def show_with_button(message, *args, **kwargs):
        _toast(message)

    @staticmethod
    def show_copied_to_clipboard(*args, **kwargs):
        _unsupported("clipboard")

    def __getattr__(self, item):
        return lambda message="", *args, **kwargs: _toast(message)


def _run_now(func, delay=0):
    if delay:
        time.sleep(min(float(delay) / 1000.0, 2.0))
    func()


def _send(peer, text):
    try:
        peer = int(peer)
    except (TypeError, ValueError):
        _unsupported("sending to a non-numeric dialog")
    if not _call("messages.send", {"peer": peer, "text": str(text)[:4096]}):
        raise PermissionError("the client refused to send this message")


def _send_message(params, *args, **kwargs):
    if isinstance(params, dict):
        peer = params.get("peer") or params.get("dialog_id")
        text = params.get("message") or params.get("text") or ""
    else:
        peer = getattr(params, "peer", None) or getattr(params, "dialog_id", None)
        text = getattr(params, "message", None) or getattr(params, "text", "") or ""
    _send(peer, text)


def _send_text(peer, text, *args, **kwargs):
    _send(peer, text)


def _make_modules():
    base = types.ModuleType("base_plugin")
    for name, value in (
        ("BasePlugin", BasePlugin), ("HookResult", HookResult),
        ("HookStrategy", HookStrategy), ("AppEvent", AppEvent),
        ("MenuItemType", MenuItemType), ("MenuItemData", MenuItemData),
        ("MethodHook", MethodHook), ("MethodReplacement", MethodReplacement),
    ):
        setattr(base, name, value)

    bulletin = types.ModuleType("ui.bulletin")
    bulletin.BulletinHelper = BulletinHelper()

    android = types.ModuleType("android_utils")
    android.log = lambda data: _log("[%s] %s" % (_plugin_id, data))
    android.run_on_ui_thread = _run_now
    android.safe_call = lambda fn, *a, **k: fn(*a, **k)
    android.R = lambda fn: fn
    android.dp = lambda value: int(round(float(value)))
    android.__getattr__ = lambda name: _Unsupported("android_utils").__getattr__(name)

    client = types.ModuleType("client_utils")
    client.send_message = _send_message
    client.send_text = _send_text
    client.run_on_queue = lambda fn, *a, **k: fn()
    client.get_last_fragment = lambda: None
    client.get_current_fragment = lambda: None
    client.get_selected_account = lambda: 0
    client.show_info_bulletin = lambda message, *a, **k: _toast(message)
    client.show_error_bulletin = lambda message, *a, **k: _toast(message)
    client.__getattr__ = lambda name: _Unsupported("client_utils").__getattr__(name)
    return {
        "base_plugin": base,
        "ui.bulletin": bulletin,
        "android_utils": android,
        "client_utils": client,
    }


# Event payloads ---------------------------------------------------------------

class _Obj:
    def __init__(self, **values):
        self.__dict__.update(values)

    def __getattr__(self, item):
        return None

    def __repr__(self):
        return "<%s>" % ", ".join("%s=%r" % kv for kv in self.__dict__.items())


def _peer(dialog_id):
    dialog_id = int(dialog_id or 0)
    if dialog_id > 0:
        return _Obj(user_id=dialog_id, chat_id=0, channel_id=0)
    if dialog_id < -1000000000000:
        return _Obj(user_id=0, chat_id=0, channel_id=abs(dialog_id) - 1000000000000)
    return _Obj(user_id=0, chat_id=abs(dialog_id), channel_id=0)


class SendMessageParams:
    def __init__(self, peer=None, message="", reply_to=0):
        self.peer = peer
        self.message = str(message or "")
        self.caption = None
        self.entities = []
        self.replyToMsg = _Obj(id=int(reply_to)) if reply_to else None
        self.replyToTopMsg = None
        self.replyQuote = None
        self.notify = True
        self.scheduleDate = 0
        self.searchLinks = True

    @property
    def text(self):
        return self.message

    @text.setter
    def text(self, value):
        self.message = str(value or "")

    @property
    def dialog_id(self):
        return self.peer

    @property
    def peer_id(self):
        return self.peer


def _message(data):
    dialog_id = int(data.get("dialog_id") or 0)
    sender_id = int(data.get("sender_id") or 0)
    return _Obj(
        id=int(data.get("id") or 0),
        message=str(data.get("text") or ""),
        out=bool(data.get("out")),
        date=int(data.get("date") or 0),
        dialog_id=dialog_id,
        peer_id=_peer(dialog_id),
        from_id=_peer(sender_id) if sender_id else _peer(dialog_id),
    )


# Loading and dispatch -----------------------------------------------------------

def load(path, plugin_id, transport):
    """Import the plugin with the shim modules and start it."""
    global _transport, _plugin_id, _instance
    _transport = transport
    _plugin_id = plugin_id
    for name, module in _make_modules().items():
        sys.modules[name] = module
    import ui  # real package: settings descriptors are pure data
    ui.bulletin = sys.modules["ui.bulletin"]
    spec = importlib.util.spec_from_file_location(
        "oxd_isolated_plugin", path,
        loader=importlib.machinery.SourceFileLoader("oxd_isolated_plugin", path))
    if spec is None or spec.loader is None:
        raise ImportError("cannot load isolated plugin")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    plugin_class = None
    for value in vars(module).values():
        if (isinstance(value, type) and issubclass(value, BasePlugin)
                and value is not BasePlugin):
            plugin_class = value
    if plugin_class is None:
        raise RuntimeError("No BasePlugin subclass found")
    instance = plugin_class()
    instance.id = plugin_id
    _instance = instance
    _hooks["settings"] = type(instance).create_settings is not BasePlugin.create_settings
    if type(instance).on_update_hook is not BasePlugin.on_update_hook:
        _hooks["updates"] = True
    instance.on_plugin_load()
    return instance


def unload():
    if _instance is not None:
        _instance.on_plugin_unload()


def hooks():
    return dict(_hooks)


def _strategy(result):
    return getattr(result, "strategy", HookStrategy.DEFAULT) if result is not None else None


def _on_send(data):
    if not _hooks["send"]:
        return {"strategy": "default"}
    params = SendMessageParams(
        data.get("peer"), data.get("text", ""), data.get("reply_to", 0))
    before = params.message
    try:
        result = _instance.on_send_message_hook(int(data.get("account") or 0), params)
    except TypeError:
        result = _instance.on_send_message_hook(params)
    strategy = _strategy(result)
    if getattr(result, "params", None) is not None:
        params = result.params
    if strategy == HookStrategy.CANCEL:
        return {"strategy": "cancel"}
    text = str(getattr(params, "message", None) or getattr(params, "caption", None) or "")
    if strategy in (HookStrategy.MODIFY, HookStrategy.MODIFY_FINAL) or text != before:
        return {"strategy": "modify", "text": text[:4096]}
    return {"strategy": "default"}


def _on_update(data):
    name = str(data.get("name") or "")
    message = data.get("message")
    if not _hooks["updates"] or not isinstance(message, dict):
        return None
    update = _Obj(message=_message(message), pts=0, pts_count=0)
    _instance.on_update_hook(name, int(data.get("account") or 0), update)
    return None


def _settings_page(page):
    import ui.settings as settings
    key = settings.page_key(_plugin_id, page)
    if not page:
        settings.unregister_pages(_plugin_id)
        items = _instance.create_settings() or []
    else:
        parent, _, index = page.rpartition("/")
        parent_key = settings.page_key(_plugin_id, parent)
        if parent_key not in settings._registered:
            _settings_page(parent)
        item = settings.find_item(parent_key, int(index))
        create = getattr(item, "create_sub_fragment", None)
        items = (create() or []) if callable(create) else []
    flat = settings.register_items(key, items)
    rows = []
    for index, item in enumerate(flat):
        try:
            row = settings.describe(item, index)
        except Exception as error:
            row = {"index": index, "kind": "unsupported",
                   "api": type(item).__name__, "text": str(error)[:120]}
        if row is None:
            continue
        row = settings.json_safe(row)
        if row.get("kind") == "selector":
            row["selector_values"] = [
                settings.selector_stored_value(item, i)
                for i in range(len(row.get("items") or []))]
        rows.append(row)
    return rows


def _on_setting_changed(data):
    import ui.settings as settings
    page = str(data.get("page") or "")
    item = settings.find_item(settings.page_key(_plugin_id, page), int(data.get("index", -1)))
    if item is None:
        return False
    value = data.get("value")
    if type(item).__name__.lower() == "selector":
        value = settings.selector_stored_value(item, value)
    key = getattr(item, "key", None)
    if key:
        _instance.set_setting(key, value)
    callback = getattr(item, "on_change", None)
    if callable(callback):
        callback(value)
    return True


def _on_setting_click(data):
    import ui.settings as settings
    page = str(data.get("page") or "")
    index = int(data.get("index", -1))
    item = settings.find_item(settings.page_key(_plugin_id, page), index)
    if item is None:
        return False
    if data.get("long"):
        callback = getattr(item, "on_long_click", None)
    else:
        callback = getattr(item, "on_click", None)
        if callback is None and callable(getattr(item, "create_sub_fragment", None)):
            return {"page": "%s/%d" % (page, index)}
    if not callable(callback):
        return False
    view = _Obj()
    try:
        callback(view)
    except TypeError:
        callback()
    return True


def handle(name, data):
    data = data if isinstance(data, dict) else {}
    if name == "send_message":
        return _on_send(data)
    if name == "update":
        return _on_update(data)
    if name == "app_event":
        _instance.on_app_event(str(data.get("event") or ""))
        return None
    if name == "settings":
        return _settings_page(str(data.get("page") or ""))
    if name == "setting_changed":
        return _on_setting_changed(data)
    if name == "setting_click":
        return _on_setting_click(data)
    raise ValueError("unknown event")
