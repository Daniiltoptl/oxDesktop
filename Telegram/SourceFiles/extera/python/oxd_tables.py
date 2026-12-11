"""Telegram TableView for plugins hooking Android info sheets.

Plugins such as "Gift ID" hook ``StarGiftSheet.set`` and call
``tableView.addRow(title, value, buttonText, runnable)``. The desktop
fires that hook when its own gift info box is built and turns the
collected rows into rows of the box's table; a click on the row button
runs the plugin's runnable.
"""

import itertools
import threading

_lock = threading.Lock()
_actions = {}
_counter = itertools.count(1)
_MAX_ACTIONS = 256


def _text(value):
    if value is None:
        return ""
    to_string = getattr(value, "toString", None)
    if callable(to_string) and not isinstance(value, str):
        try:
            return str(to_string())
        except Exception:
            pass
    return str(value)


class TableView:
    _java_name = "org.telegram.ui.Components.TableView"

    def __init__(self, context=None, resources_provider=None, *args):
        self._rows = []

    def addRow(self, title=None, value=None, button=None, action=None, *rest):
        # addRow(title, View) has no text to show on desktop.
        if value is not None and not isinstance(value, str) and \
                not callable(getattr(value, "toString", None)):
            value = ""
        if isinstance(button, (list, tuple)):
            button = None
        if isinstance(action, (list, tuple)):
            action = None
        row = _TableRow(_text(title), _text(value), _text(button), action)
        self._rows.append(row)
        return row

    def addFullRow(self, text=None, *rest):
        row = _TableRow("", _text(text), "", None)
        self._rows.append(row)
        return row

    def addRowUser(self, title=None, account=0, dialog_id=0, action=None, *rest):
        row = _TableRow(_text(title), str(dialog_id), "", None)
        self._rows.append(row)
        return row

    def addRowUnpadded(self, title=None, value=None, *rest):
        return self.addRow(title, value)

    def getRowCount(self):
        return len(self._rows)

    def removeAllViews(self):
        self._rows = []

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        return lambda *args, **kwargs: None


class _TableRow:
    def __init__(self, label, value, button, action):
        self.label = label
        self.value = value
        self.button = button
        self.action = action

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        return lambda *args, **kwargs: None


class _UItem:
    _java_name = "org.telegram.ui.Components.UItem"

    def __init__(self, view=None):
        self.view = view

    @classmethod
    def asCustom(cls, *args):
        view = next((a for a in args if isinstance(a, TableView)), args[-1] if args else None)
        return cls(view)

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        return lambda *args, **kwargs: self


class StarGiftSheet:
    """``thisObject`` of StarGiftSheet.set hooks on desktop."""
    _java_name = "org.telegram.ui.Stars.StarGiftSheet"

    def __init__(self):
        self.tableView = TableView()

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        import _compat
        return _compat.lenient("org.telegram.ui.Stars.StarGiftSheet()", item)


def rows_of(table, plugin_id):
    result = []
    for row in getattr(table, "_rows", []):
        token = ""
        if row.button and row.action is not None:
            token = "t%d" % next(_counter)
            with _lock:
                _actions[token] = (plugin_id, row.action)
                while len(_actions) > _MAX_ACTIONS:
                    _actions.pop(next(iter(_actions)))
        result.append({"label": row.label, "value": row.value,
                       "button": row.button if token else "", "token": token})
    return result


def take_action(token):
    with _lock:
        return _actions.get(str(token))


def gift_args(args):
    """Arguments of the StarGiftSheet.set overload matching the desktop box."""
    from org.telegram.tgnet.tl import TL_stars
    gift_id = int(str(args.get("gift_id") or "0") or 0)
    if args.get("unique"):
        gift = TL_stars.TL_starGiftUnique()
        gift.id = gift_id
        gift.slug = str(args.get("slug") or "")
        gift.title = str(args.get("title") or "")
        return "TL_starGiftUnique", [gift, False]
    gift = TL_stars.TL_starGift()
    gift.id = gift_id
    saved = TL_stars.TL_savedStarGift()
    saved.gift = gift
    return "SavedStarGift", [saved, None]


def shims():
    return {"org.telegram.ui.Components": {"TableView": TableView, "UItem": _UItem}}
