"""User-visible strings of the Python runtime.

Texts live in langs/oxdesktop_python_<code>.strings (Crowdin-managed, the
same "key" = "value"; format as the client's oxdesktop_*.strings). English
is the source and the per-key fallback, so a partially translated or
missing language never shows raw keys.

All files are read once at import: lookups later run while the plugin
sandbox guards file access, so they must not touch the filesystem.
"""

import os
import re
import threading

_DIRECTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "langs")
_PREFIX = "oxdesktop_python_"
_SUFFIX = ".strings"
_ENTRY = re.compile(r'"((?:lng|ox)_[A-Za-z0-9_#]+)"\s*=\s*"((?:[^"\\]|\\.)*)";')
_ESCAPE = re.compile(r'\\(u[0-9A-Fa-f]{4}|.)', re.S)
_ALIASES = {
    "russian": "ru", "ukrainian": "uk", "belarusian": "be", "english": "en",
    "spanish": "es", "german": "de", "french": "fr", "italian": "it",
    "portuguese": "pt", "turkish": "tr", "polish": "pl",
}
_LOCK = threading.Lock()
_TABLES = {}


def _unescape(value):
    def replace(match):
        token = match.group(1)
        if token == "n":
            return "\n"
        if token[0] == "u" and len(token) == 5:
            return chr(int(token[1:], 16))
        return token
    return _ESCAPE.sub(replace, value)


def _parse(text):
    return {key: _unescape(value) for key, value in _ENTRY.findall(text)}


def _load_all():
    tables = {}
    try:
        names = os.listdir(_DIRECTORY)
    except OSError:
        names = []
    for name in names:
        if not (name.startswith(_PREFIX) and name.endswith(_SUFFIX)):
            continue
        code = name[len(_PREFIX):-len(_SUFFIX)].lower()
        try:
            with open(os.path.join(_DIRECTORY, name), encoding="utf-8") as handle:
                tables[code] = _parse(handle.read())
        except (OSError, UnicodeDecodeError):
            continue
    tables.setdefault("en", {})
    return tables


_TABLES = _load_all()


def normalize(code):
    """Map a client, Crowdin or OS language id to a two-letter code."""
    value = str(code or "").strip().lower().replace("_", "-")
    if value.startswith("oxdesktop-"):
        value = value[len("oxdesktop-"):]
    value = value.split("-", 1)[0].split(".", 1)[0]
    return _ALIASES.get(value, value)


def languages():
    return sorted(_TABLES)


def has_language(code):
    return normalize(code) in _TABLES


def current_language():
    try:
        import oxd_java
        return normalize(oxd_java.language()) or "en"
    except Exception:
        return "en"


def tr(key, language=None, **kwargs):
    """Translate `key`, falling back to English and then to the key itself."""
    code = normalize(language) if language else current_language()
    with _LOCK:
        template = _TABLES.get(code, {}).get(key)
        if template is None:
            template = _TABLES["en"].get(key, key)
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        # A broken translation must not hide the message: use English.
        english = _TABLES["en"].get(key, key)
        try:
            return english.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return english
