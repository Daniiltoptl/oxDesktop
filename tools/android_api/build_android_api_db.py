"""Build the Android API metadata database used by the plugin Java shim.

Plugins written for exteraGram reflect over Telegram-Android classes
(getClass().getDeclaredMethods(), getSuperclass(), static constants such as
CubicBezierInterpolator.EASE_OUT, listener interfaces). oxDesktop has no JVM,
so the shim answers these from metadata extracted here from the Java sources
of Telegram-Android and exteraGram.

The parser is deliberately simple (comments/literals stripped, brace
tracking, regex declarations). It never executes or compiles the sources.

Usage:
    python -I build_android_api_db.py <out.json.gz> <java_root> [<java_root>...]
"""

import gzip
import json
import os
import re
import sys


_MODIFIERS = (
    "public", "private", "protected", "static", "final", "abstract",
    "synchronized", "native", "transient", "volatile", "strictfp",
    "default", "sealed", "non-sealed",
)
_CLASS_RE = re.compile(
    r"(?:@\w+(?:\([^)]*\))?\s*)*"
    r"((?:(?:%s)\s+)*)(class|interface|enum|@interface|record)\s+(\w+)"
    r"(?:\s*<[^{]*?>)?"
    r"(?:\s*\([^)]*\))?"
    r"(?:\s+extends\s+([\w.$<>,\s?\[\]]+?))?"
    r"(?:\s+implements\s+([\w.$<>,\s?\[\]]+?))?"
    r"(?:\s+permits\s+[\w.,\s]+?)?\s*$" % "|".join(m.replace("-", r"\-") for m in _MODIFIERS),
    re.S)
_METHOD_RE = re.compile(
    r"^(?:@\w+(?:\([^)]*\))?\s*)*((?:(?:%s)\s+)*)(?:<[^()]*?>\s*)?"
    r"([\w.$<>\[\],?\s]+?)\s+(\w+)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)"
    r"(?:\s*\[\s*\])*(?:\s+throws\s+[\w.$,\s]+)?\s*(?:default\s+.*)?$"
    % "|".join(_MODIFIERS), re.S)
_CTOR_RE = re.compile(
    r"^(?:@\w+(?:\([^)]*\))?\s*)*((?:(?:%s)\s+)*)(\w+)\s*\(([^()]*)\)"
    r"(?:\s+throws\s+[\w.$,\s]+)?\s*$" % "|".join(_MODIFIERS), re.S)
_FIELD_RE = re.compile(
    r"^(?:@\w+(?:\([^)]*\))?\s*)*((?:(?:%s)\s+)*)([\w.$<>\[\],?\s]+?)\s+(\w+)\s*(?:\[\s*\])*\s*(=\s*(.*))?$"
    % "|".join(_MODIFIERS), re.S)
_MOD_BITS = {"public": 1, "private": 2, "protected": 4, "static": 8, "final": 16,
             "synchronized": 32, "volatile": 64, "transient": 128, "native": 256,
             "abstract": 1024, "strictfp": 2048}


def _mods(text):
    """java.lang.reflect.Modifier bit mask for a modifier list."""
    return sum(_MOD_BITS.get(word, 0) for word in set((text or "").split()))


_NEW_RE = re.compile(r"^new\s+([\w.$]+)\s*(?:<[^>]*>)?\s*\((.*)\)\s*$", re.S)
_LITERAL_ARG = re.compile(r"^-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?[fFdDlL]?$|^(?:true|false|null)$")
_KEYWORDS = frozenset((
    "if", "for", "while", "switch", "catch", "synchronized", "return", "new",
    "else", "do", "try", "finally", "throw", "case", "assert", "super", "this",
))


def _strip(source):
    """Remove comments, string and char literal contents."""
    out = []
    i, n = 0, len(source)
    while i < n:
        c = source[i]
        if c == "/" and i + 1 < n and source[i + 1] == "/":
            j = source.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and i + 1 < n and source[i + 1] == "*":
            j = source.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif source.startswith('"""', i):
            j = source.find('"""', i + 3)
            i = n if j < 0 else j + 3
            out.append('""')
        elif c == '"' or c == "'":
            j = i + 1
            while j < n and source[j] != c:
                j += 2 if source[j] == "\\" else 1
            i = j + 1
            out.append(c + c)
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _clean_type(text):
    text = re.sub(r"@\w+(\([^)]*\))?", "", text or "")
    depth, result = 0, []
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif depth == 0:
            result.append(ch)
    return re.sub(r"\s+", "", "".join(result)).replace("...", "[]")


def _split_top(text, sep=","):
    parts, depth, current = [], 0, []
    for ch in text:
        if ch in "<([{":
            depth += 1
        elif ch in ">)]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    if "".join(current).strip():
        parts.append("".join(current))
    return parts


def _param_types(params):
    types = []
    for param in _split_top(params):
        param = re.sub(r"@\w+(\([^)]*\))?", "", param).strip()
        param = re.sub(r"^(final\s+)+", "", param)
        if not param:
            continue
        pieces = param.rsplit(None, 1)
        types.append(_clean_type(pieces[0] if len(pieces) == 2 else param))
    return types


def parse_file(path, db):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            source = _strip(handle.read())
    except OSError:
        return
    package = ""
    match = re.search(r"^\s*package\s+([\w.]+)\s*;", source, re.M)
    if match:
        package = match.group(1)
    imports = {}
    for imp in re.finditer(r"^\s*import\s+(static\s+)?([\w.]+)(\.\*)?\s*;", source, re.M):
        if not imp.group(1) and not imp.group(3):
            imports[imp.group(2).rsplit(".", 1)[-1]] = imp.group(2)

    stack = []  # [fqcn, depth_of_body]
    depth = 0
    statement = []
    body_starts = []
    i, n = 0, len(source)
    # Skip the header (package/imports) quickly: they end with ';' at depth 0.
    while i < n:
        ch = source[i]
        if ch == "{":
            header = "".join(statement).strip()
            statement = []
            current = stack[-1] if stack else None
            at_class_level = (current is None and depth == 0) or (
                current is not None and depth == current[1])
            if at_class_level:
                cls = _CLASS_RE.search(header)
                if cls and (current is None or not re.search(r"=\s*new\b", header)):
                    name = cls.group(3)
                    fqcn = ("%s$%s" % (current[0], name) if current
                            else ("%s.%s" % (package, name) if package else name))
                    kind = {"class": "c", "interface": "i", "enum": "e",
                            "@interface": "a", "record": "r"}[cls.group(2)]
                    supers = [_clean_type(t) for t in _split_top(cls.group(4) or "")]
                    ifaces = [_clean_type(t) for t in _split_top(cls.group(5) or "")]
                    if kind == "i":
                        ifaces, supers = ifaces + supers, []
                    entry = db.setdefault(fqcn, {"k": kind, "s": None, "i": [], "m": [], "f": []})
                    entry["k"] = kind
                    entry["_imports"] = imports
                    entry["_package"] = package
                    entry["_outer"] = current[0] if current else None
                    entry["_simple"] = name
                    entry["s"] = supers[0] if supers else None
                    entry["i"] = ifaces
                    if "static" not in (cls.group(1) or "") and current and kind == "c":
                        entry["inner"] = 1
                    depth += 1
                    stack.append([fqcn, depth])
                    i += 1
                    continue
                if current is not None:
                    _member(db[current[0]], header, body=True)
            depth += 1
            i += 1
            continue
        if ch == "}":
            if stack and depth == stack[-1][1]:
                stack.pop()
            depth -= 1
            statement = []
            i += 1
            continue
        if ch == ";":
            current = stack[-1] if stack else None
            if current is not None and depth == current[1]:
                _member(db[current[0]], "".join(statement).strip(), body=False)
            statement = []
            i += 1
            continue
        if stack and depth == stack[-1][1] or not stack:
            statement.append(ch)
        i += 1


def _member(entry, header, body):
    if not header or header.startswith(("static", "{")) and header.strip() == "static":
        return
    header = header.strip()
    # Enum constants share the first statement: "A, B(1), C;" - skip them.
    if entry["k"] == "e" and "(" not in header.split("=")[0] and "," in header and " " not in header.replace(", ", ","):
        return
    match = _METHOD_RE.match(header)
    if match and match.group(3) not in _KEYWORDS and "=" not in header.split("(")[0]:
        modifiers = match.group(1) or ""
        ret = _clean_type(match.group(2))
        name = match.group(3)
        simple = entry.get("_simple")
        if ret in _MODIFIERS or name == simple:
            entry.setdefault("c", []).append(_param_types(match.group(4)))
            return
        if ret and ret not in _KEYWORDS and not ret.startswith("@"):
            entry["m"].append([name, _mods(modifiers), ret,
                               _param_types(match.group(4))])
            return
    ctor = _CTOR_RE.match(header)
    if ctor and ctor.group(2) not in _KEYWORDS:
        entry.setdefault("c", []).append(_param_types(ctor.group(3)))
        return
    if body:
        # "Type field = new X() { ... }" anonymous initializer or array init.
        header = header.rstrip("{").strip()
    field = _FIELD_RE.match(header)
    if field and field.group(3) not in _KEYWORDS:
        modifiers = field.group(1) or ""
        ftype = _clean_type(field.group(2))
        if not ftype or ftype in _KEYWORDS:
            return
        init = None
        value = (field.group(5) or "").strip()
        new = _NEW_RE.match(value)
        if new and "static" in modifiers:
            args = [a.strip() for a in _split_top(new.group(2))]
            if all(_LITERAL_ARG.match(a) for a in args):
                init = [_clean_type(new.group(1))] + [a.rstrip("fFdDlL") for a in args]
        elif "static" in modifiers and "final" in modifiers and _LITERAL_ARG.match(value or "x"):
            init = ["=", value.rstrip("fFdDlL")]
        entry["f"].append([field.group(3), _mods(modifiers), ftype, init])


def _resolve(db, entry, name):
    if not name:
        return None
    if "." in name and name in db:
        return name
    head, _, rest = name.partition(".")
    candidates = []
    imports = entry.get("_imports", {})
    if head in imports:
        candidates.append(imports[head] + ("$" + rest.replace(".", "$") if rest else ""))
    outer = entry.get("_outer")
    while outer:
        candidates.append("%s$%s" % (outer, name.replace(".", "$")))
        outer = db.get(outer, {}).get("_outer")
    package = entry.get("_package")
    if package:
        candidates.append("%s.%s" % (package, name.replace(".", "$")))
    for prefix in ("java.lang.", "android.view.", "android.widget."):
        candidates.append(prefix + name)
    for candidate in candidates:
        if candidate in db:
            return candidate
    if head in imports:
        return imports[head] + ("$" + rest.replace(".", "$") if rest else "")
    return name if "." in name else ("java.lang." + name if name in (
        "Object", "Runnable", "Thread", "Enum", "Exception", "RuntimeException") else name)


def build(roots):
    db = {}
    for root in roots:
        for directory, _dirs, files in os.walk(root):
            for name in files:
                if name.endswith(".java"):
                    parse_file(os.path.join(directory, name), db)
    for fqcn, entry in db.items():
        entry["s"] = _resolve(db, entry, entry["s"])
        entry["i"] = [_resolve(db, entry, i) for i in entry["i"] if i]
        for field in entry["f"]:
            if field[3] and field[3][0] != "=":
                field[3][0] = _resolve(db, entry, field[3][0])
    for entry in db.values():
        for key in ("_imports", "_package", "_outer", "_simple"):
            entry.pop(key, None)
        # Deduplicate overloads by (name, static, params).
        seen, methods = set(), []
        for method in entry["m"]:
            key = (method[0], method[1], tuple(method[3]))
            if key not in seen:
                seen.add(key)
                methods.append(method)
        entry["m"] = methods
        if not entry["f"]:
            entry.pop("f")
        if not entry["i"]:
            entry.pop("i")
        if not entry["m"]:
            entry.pop("m")
        if entry.get("s") is None:
            entry.pop("s", None)
    return db


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    db = build(argv[2:])
    # Each class is stored as its own JSON string so the client keeps only
    # ~10 MB of strings in memory and decodes a class when it is reflected on.
    classes = {name: json.dumps(entry, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
               for name, entry in db.items()}
    payload = json.dumps({"version": 2, "classes": classes}, separators=(",", ":"),
                         ensure_ascii=False, sort_keys=True).encode("utf-8")
    with gzip.open(argv[1], "wb", compresslevel=9) as out:
        out.write(payload)
    methods = sum(len(e.get("m", [])) for e in db.values())
    print("classes %d, methods %d, raw %d KB, gz %d KB" % (
        len(db), methods, len(payload) // 1024, os.path.getsize(argv[1]) // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
