"""Decide whether an ordinary plugin can run in the isolated worker.

The worker serves only the API subset in isolated_compat.py. A plugin is
isolated automatically when static analysis finds nothing outside that
subset; otherwise it keeps running in-process and the UI marks it as not
isolated, listing why. The check is conservative: anything unknown (an
import, an attribute of a client module, a request hook) keeps the plugin
in-process rather than isolating a plugin that would then break.

This is a compatibility check, not a security decision: code in the worker
is contained by the OS policy whatever it does.
"""

import ast


# Pure standard-library modules that need no client or OS access beyond what
# the worker already denies.
_STDLIB = frozenset((
    "re", "json", "math", "cmath", "random", "time", "datetime", "calendar",
    "string", "textwrap", "unicodedata", "collections", "collections.abc",
    "itertools", "functools", "operator", "typing", "dataclasses", "enum",
    "html", "html.parser", "urllib.parse", "base64", "binascii", "hashlib",
    "hmac", "uuid", "copy", "decimal", "fractions", "statistics", "bisect",
    "heapq", "struct", "zlib", "difflib", "secrets", "traceback", "abc",
    "contextlib", "types", "warnings", "inspect", "locale", "pprint",
    "__future__",
))

_SDK = frozenset(("base_plugin", "ui", "ui.settings", "ui.bulletin"))

_MODULE_ATTRS = {
    "android_utils": frozenset(("log", "run_on_ui_thread", "safe_call", "R", "dp")),
    "client_utils": frozenset((
        "send_message", "send_text", "run_on_queue", "get_selected_account",
        "show_info_bulletin", "show_error_bulletin",
    )),
}

# Calls or names that need the Java bridge, client internals or hooks the
# worker cannot broker.
_FORBIDDEN_NAMES = frozenset((
    "hook_method", "hook_all_methods", "hook_all_constructors",
    "add_menu_item", "find_class", "jclass", "dynamic_proxy",
    "__import__", "send_request", "get_messages_controller",
    "get_last_fragment", "get_current_fragment", "get_account_instance",
    "get_send_messages_helper", "get_notification_center",
))

_FORBIDDEN_METHODS = frozenset((
    "pre_request_hook", "post_request_hook", "on_updates_hook",
))

_UPDATE_HOOKS = frozenset(("updateNewMessage", "TL_updateNewMessage", "on_send_message_hook"))

MAX_SOURCE = 2 * 1024 * 1024


def _module_allowed(name):
    return name in _STDLIB or name in _SDK or name in _MODULE_ATTRS


def check(source, meta=None):
    """Return (compatible, reasons) for a plugin's source text."""
    meta = meta or {}
    reasons = []
    if meta.get("requirements"):
        reasons.append("external requirements")
    if meta.get("format") == "elyx" or meta.get("is_archive"):
        reasons.append("archive plugin")
    if isinstance(source, bytes):
        try:
            source = source.decode("utf-8")
        except UnicodeDecodeError:
            return False, reasons + ["source is not UTF-8"]
    if len(source) > MAX_SOURCE:
        return False, reasons + ["source is too large"]
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return False, reasons + ["source cannot be parsed"]

    imported = {}  # local alias -> module for client modules
    has_plugin_class = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if not _module_allowed(alias.name):
                    reasons.append("import " + alias.name)
                elif alias.name in _MODULE_ATTRS:
                    imported[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level or not _module_allowed(module):
                reasons.append("import from " + ("." * node.level) + module)
                continue
            allowed = _MODULE_ATTRS.get(module)
            for alias in node.names:
                if alias.name == "*":
                    if allowed is not None:
                        reasons.append("from %s import *" % module)
                elif allowed is not None and alias.name not in allowed:
                    reasons.append("%s.%s" % (module, alias.name))
        elif isinstance(node, ast.Attribute):
            if node.attr in _FORBIDDEN_NAMES:
                reasons.append(node.attr)
            if (isinstance(node.value, ast.Name)
                    and node.value.id in imported
                    and node.attr not in _MODULE_ATTRS[imported[node.value.id]]):
                reasons.append("%s.%s" % (imported[node.value.id], node.attr))
        elif isinstance(node, ast.Name):
            if node.id in _FORBIDDEN_NAMES:
                reasons.append(node.id)
        elif isinstance(node, ast.ClassDef):
            bases = {getattr(base, "id", getattr(base, "attr", "")) for base in node.bases}
            if "BasePlugin" in bases:
                has_plugin_class = True
                for item in node.body:
                    if (isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                            and item.name in _FORBIDDEN_METHODS):
                        reasons.append("method " + item.name)
        elif isinstance(node, ast.Call):
            func = node.func
            name = getattr(func, "attr", getattr(func, "id", ""))
            if name == "add_hook":
                literal = (node.args and isinstance(node.args[0], ast.Constant)
                           and isinstance(node.args[0].value, str))
                if not literal or node.args[0].value not in _UPDATE_HOOKS:
                    reasons.append("request hook")
            elif isinstance(func, ast.Name) and name in ("eval", "exec", "compile"):
                # Dynamic code may use any API; keep it in-process.
                reasons.append(name)
        elif isinstance(node, (ast.AsyncFunctionDef, ast.Await)):
            reasons.append("async code")
    if not has_plugin_class:
        reasons.append("no BasePlugin subclass")
    seen = []
    for reason in reasons:
        if reason not in seen:
            seen.append(reason)
    return not seen, seen[:12]


def check_file(path, meta=None):
    try:
        with open(path, "rb") as handle:
            source = handle.read(MAX_SOURCE + 1)
    except OSError:
        return False, ["source cannot be read"]
    return check(source, meta)
