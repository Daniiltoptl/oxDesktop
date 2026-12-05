import ast
import hashlib
import io
import json
import os
import re
import sys
import threading
import urllib.request
import zipfile

from package_names import canonicalize_requirement, imports_for_distribution

_lock = threading.RLock()
_target = None
_failed = {}


def _get_user_agent() -> str:
    try:
        from client_utils import get_app_version
        return f"oxDesktop/{get_app_version()}"
    except Exception:
        pass
    return "oxDesktop/7.4.3.3"

_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def configure(target: str):
    global _target
    _target = target
    os.makedirs(target, exist_ok=True)
    if target not in sys.path:
        sys.path.append(target)


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement_parts(spec: str):
    spec = canonicalize_requirement(spec or "")
    match = _NAME_RE.match(spec or "")
    if not match:
        return "", ""
    name = match.group(1)
    tail = (spec[match.end():].split(";", 1)[0].strip())
    if tail.startswith("["):
        end = tail.find("]")
        tail = tail[end + 1:].strip() if end >= 0 else ""
    return name, tail


def _version_key(version: str):
    """Small stdlib-only PEP 440 ordering subset for common release versions."""
    value = str(version or "").strip().lower().lstrip("v")
    epoch = 0
    if "!" in value:
        raw_epoch, value = value.split("!", 1)
        if not raw_epoch.isdigit():
            raise ValueError(f"invalid version: {version}")
        epoch = int(raw_epoch)
    release_text = re.match(r"\d+(?:\.\d+)*", value)
    if not release_text:
        raise ValueError(f"invalid version: {version}")
    release = [int(part) for part in release_text.group(0).split(".")]
    while len(release) > 1 and release[-1] == 0:
        release.pop()
    suffix = value[release_text.end():].replace("-", ".").replace("_", ".")
    pre = re.search(r"(?:^|\.)(a|alpha|b|beta|c|rc|pre|preview)(\d*)", suffix)
    post = re.search(r"(?:^|\.)(?:post|rev|r)(\d*)", suffix)
    dev = re.search(r"(?:^|\.)(?:dev)(\d*)", suffix)
    stage = {"a": 0, "alpha": 0, "b": 1, "beta": 1,
             "c": 2, "rc": 2, "pre": 2, "preview": 2}
    if pre:
        pre_key = (0, stage[pre.group(1)], int(pre.group(2) or 0))
    elif dev and not post:
        pre_key = (-1, 0, 0)
    else:
        pre_key = (1, 0, 0)
    post_key = (1, int(post.group(1) or 0)) if post else (0, 0)
    dev_key = (0, int(dev.group(1) or 0)) if dev else (1, 0)
    local = suffix.split("+", 1)[1] if "+" in suffix else ""
    local_key = tuple((0, int(part)) if part.isdigit() else (1, part)
                      for part in re.split(r"[._-]", local) if part)
    return epoch, tuple(release), pre_key, post_key, dev_key, local_key


def _specifier_satisfied(version: str, specifier: str) -> bool:
    if not specifier:
        return True
    try:
        actual = _version_key(version)
    except ValueError:
        return False
    for raw in specifier.split(","):
        clause = raw.strip()
        if not clause:
            continue
        match = re.match(r"(===|~=|==|!=|<=|>=|<|>)(.*)$", clause)
        if not match:
            return False
        operator, expected = match.groups()
        expected = expected.strip()
        if operator == "===":
            if version.lower() != expected.lower():
                return False
            continue
        if operator in ("==", "!=") and expected.endswith(".*"):
            prefix = expected[:-2].lower().lstrip("v")
            matches = version.lower().lstrip("v").startswith(prefix + ".") \
                or version.lower().lstrip("v") == prefix
            if matches == (operator == "!="):
                return False
            continue
        try:
            required = _version_key(expected)
        except ValueError:
            return False
        comparison_actual = actual
        if operator in ("==", "!=") and "+" not in expected and "+" in version:
            try:
                comparison_actual = _version_key(version.split("+", 1)[0])
            except ValueError:
                return False
        if operator == "==" and comparison_actual != required:
            return False
        if operator == "!=" and comparison_actual == required:
            return False
        if operator == ">=" and actual < required:
            return False
        if operator == ">" and actual <= required:
            return False
        if operator == "<=" and actual > required:
            return False
        if operator == "<" and actual >= required:
            return False
        if operator == "~=":
            if actual < required:
                return False
            release = [int(part) for part in re.match(r"\d+(?:\.\d+)*", expected).group(0).split(".")]
            # PEP 440's compatible upper bound increments the penultimate
            # release component: ~=1.4.5 means >=1.4.5,<1.5.0, while ~=1.4
            # means >=1.4,<2.0.
            upper = (
                release[:-2] + [release[-2] + 1]
                if len(release) >= 2 else [release[0] + 1])
            upper_key = _version_key(".".join(map(str, upper)))
            if actual >= upper_key:
                return False
    return True


def _version_satisfies(version: str, specifier: str) -> bool:
    if not specifier:
        return True
    try:
        return _specifier_satisfied(version, specifier)
    except Exception:
        return False


def _distribution_importable(name: str, distribution=None) -> bool:
    import importlib.util

    modules = []
    if distribution is not None:
        try:
            top_level = distribution.read_text("top_level.txt") or ""
            modules.extend(line.strip() for line in top_level.splitlines())
        except Exception:
            pass
    modules.extend(imports_for_distribution(name))
    for module in dict.fromkeys(
            value for value in modules if value and value.isidentifier()):
        try:
            if importlib.util.find_spec(module) is not None:
                return True
        except (ImportError, ModuleNotFoundError, ValueError):
            continue
    return False


def _installed_version(name: str):
    try:
        from importlib import metadata
        distribution = metadata.distribution(name)
        if _distribution_importable(name, distribution):
            return distribution.version
    except Exception:
        pass
    norm = _normalize(name).replace("-", "_")
    if _target and os.path.isdir(_target):
        try:
            from importlib import metadata
            for distribution in metadata.distributions(path=[_target]):
                if _normalize(distribution.metadata.get("Name", "")) == _normalize(name):
                    if _distribution_importable(name, distribution):
                        return distribution.version
        except Exception:
            pass
        for entry in os.listdir(_target):
            if not entry.lower().endswith(".dist-info"):
                continue
            metadata_file = os.path.join(_target, entry, "METADATA")
            try:
                with open(metadata_file, encoding="utf-8", errors="replace") as handle:
                    headers = {}
                    for line in handle:
                        if not line.strip():
                            break
                        key, separator, value = line.partition(":")
                        if separator:
                            headers[key.strip().lower()] = value.strip()
                if _normalize(headers.get("name", "")) == _normalize(name):
                    if _distribution_importable(name):
                        return headers.get("version")
            except OSError:
                continue
    return None


def _installed(name: str, spec: str = "") -> bool:
    version = _installed_version(name)
    return version is not None and _version_satisfies(version, spec)


def _wheel_score(filename: str) -> int:
    name = filename.lower()
    if not name.endswith(".whl"):
        return -1
    tags = name[:-4].split("-")[-3:]
    python, abi, platform = tags if len(tags) == 3 else ("", "", "")
    if platform == "any" and abi == "none":
        return 3 if "py3" in python else 1
    compatible = "cp311" in python or abi == "abi3"
    if not compatible:
        return -1
    import platform as _platform
    machine = _platform.machine().lower()
    if machine in ("amd64", "x64"):
        machine = "x86_64"
    if machine == "aarch64":
        machine = "arm64"
    if sys.platform == "win32" and "win_amd64" in platform:
        return 4
    if sys.platform.startswith("linux") and "manylinux" in platform \
            and (machine in platform or (machine == "arm64" and "aarch64" in platform)):
        return 4
    if sys.platform == "darwin" and "macosx" in platform \
            and (machine in platform or "universal2" in platform):
        return 4
    return -1


def _marker_ok(marker: str) -> bool:
    if not marker:
        return True
    try:
        from packaging.markers import Marker
        return Marker(marker).evaluate()
    except ImportError:
        return _marker_ok_without_packaging(marker)
    except Exception:
        return False


_MARKER_TOKEN = re.compile(
    r'''\s*(?:(?P<string>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")'''
    r'''|(?P<operator>===|~=|==|!=|<=|>=|<|>|not\s+in\b|in\b|and\b|or\b|[()])'''
    r'''|(?P<identifier>[A-Za-z_][A-Za-z0-9_.]*))''',
    re.IGNORECASE,
)


def _marker_ok_without_packaging(marker: str) -> bool:
    """Evaluate common PEP 508 environment markers using only the stdlib."""
    import platform

    environment = {
        "implementation_name": sys.implementation.name,
        "implementation_version": platform.python_version(),
        "os_name": os.name,
        "platform_machine": platform.machine(),
        "platform_python_implementation": platform.python_implementation(),
        "platform_release": platform.release(),
        "platform_system": platform.system(),
        "platform_version": platform.version(),
        "python_full_version": platform.python_version(),
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
        "sys_platform": sys.platform,
        "extra": "",
    }
    version_variables = {
        "implementation_version", "python_full_version", "python_version",
    }
    tokens = []
    position = 0
    while position < len(marker):
        match = _MARKER_TOKEN.match(marker, position)
        if not match:
            if marker[position:].strip():
                return False
            break
        position = match.end()
        if match.group("string") is not None:
            try:
                tokens.append(("value", ast.literal_eval(match.group("string")), False))
            except (SyntaxError, ValueError):
                return False
        elif match.group("operator") is not None:
            tokens.append(("operator", re.sub(r"\s+", " ", match.group("operator").lower()), False))
        else:
            name = match.group("identifier").lower()
            if name not in environment:
                return False
            tokens.append(("value", environment[name], name in version_variables))

    cursor = 0

    def operand():
        nonlocal cursor
        if cursor >= len(tokens) or tokens[cursor][0] != "value":
            raise ValueError("expected marker value")
        value = tokens[cursor]
        cursor += 1
        return value[1], value[2]

    def comparison():
        nonlocal cursor
        if cursor < len(tokens) and tokens[cursor][0] == "operator" and tokens[cursor][1] == "(":
            cursor += 1
            value = parse_or()
            if cursor >= len(tokens) or tokens[cursor][1] != ")":
                raise ValueError("unclosed marker group")
            cursor += 1
            return value
        left, is_version = operand()
        if cursor >= len(tokens) or tokens[cursor][0] != "operator":
            raise ValueError("expected marker operator")
        operator = tokens[cursor][1]
        if operator in ("and", "or", "(", ")"):
            raise ValueError("expected comparison operator")
        cursor += 1
        right, right_is_version = operand()
        if is_version or right_is_version:
            if operator in ("in", "not in"):
                result = str(left) in str(right)
                return not result if operator == "not in" else result
            return _specifier_satisfied(str(left), operator + str(right))
        left_text, right_text = str(left), str(right)
        if operator == "==": return left_text == right_text
        if operator == "!=": return left_text != right_text
        if operator == "in": return left_text in right_text
        if operator == "not in": return left_text not in right_text
        if operator == "<": return left_text < right_text
        if operator == "<=": return left_text <= right_text
        if operator == ">": return left_text > right_text
        if operator == ">=": return left_text >= right_text
        if operator == "===": return left_text == right_text
        if operator == "~=": return False
        raise ValueError("unsupported marker operator")

    def parse_and():
        nonlocal cursor
        value = comparison()
        while cursor < len(tokens) and tokens[cursor] == ("operator", "and", False):
            cursor += 1
            right = comparison()
            value = bool(value and right)
        return value

    def parse_or():
        nonlocal cursor
        value = parse_and()
        while cursor < len(tokens) and tokens[cursor] == ("operator", "or", False):
            cursor += 1
            right = parse_and()
            value = bool(value or right)
        return value

    try:
        return bool(parse_or()) and cursor == len(tokens)
    except (IndexError, ValueError, TypeError):
        return False


def forget_failures():
    """Drop cached per-process install failures so the next ensure() retries."""
    with _lock:
        _failed.clear()


def _discard(paths):
    """Remove files created by a failed wheel extraction (best effort)."""
    parents = set()
    for path in reversed(paths):
        try:
            if os.path.isdir(path):
                parents.add(path)
            elif os.path.exists(path):
                parents.add(os.path.dirname(path))
                os.remove(path)
        except OSError:
            pass
    root = os.path.normpath(_target) if _target else ""
    for path in sorted(parents, key=len, reverse=True):
        if not path or os.path.normpath(path) == root:
            continue
        try:
            os.rmdir(path)
        except OSError:
            pass


def _install_one(spec: str, depth: int = 0):
    name, specifier = _requirement_parts(spec or "")
    if not name:
        return
    installed = _installed_version(name)
    if installed is not None:
        if _version_satisfies(installed, specifier):
            return
        if specifier:
            raise RuntimeError(
                f"shared package conflict: {name} {installed or '(version unknown)'} "
                f"is installed, but {specifier} is required")
        return
    if depth > 6:
        return
    if name in _failed:
        raise RuntimeError(_failed[name])
    url = f"https://pypi.org/pypi/{name}/json"
    request = urllib.request.Request(url, headers={"User-Agent": _get_user_agent()})
    with urllib.request.urlopen(request, timeout=20) as response:
        info = json.load(response)
    if specifier:
        try:
            versions = sorted(
                (version for version in (info.get("releases") or {})
                 if _specifier_satisfied(version, specifier)),
                key=_version_key,
                reverse=True)
        except Exception as e:
            raise RuntimeError(f"cannot resolve version constraint {specifier}: {e}")
        selected = None
        for version in versions:
            version_url = f"https://pypi.org/pypi/{name}/{version}/json"
            version_request = urllib.request.Request(
                version_url, headers={"User-Agent": _get_user_agent()})
            with urllib.request.urlopen(version_request, timeout=20) as response:
                candidate = json.load(response)
            if any(_wheel_score(item.get("filename", "")) >= 0
                   for item in (candidate.get("urls") or [])):
                selected = candidate
                break
        if selected is None:
            raise RuntimeError(f"no compatible wheel for {name}{specifier}")
        info = selected
    files = sorted(
        info.get("urls") or [],
        key=lambda f: _wheel_score(f.get("filename", "")),
        reverse=True)
    files = [f for f in files if _wheel_score(f.get("filename", "")) >= 0]
    if not files:
        _failed[name] = f"no compatible wheel for {name}"
        raise RuntimeError(_failed[name])
    wheel = files[0]
    request = urllib.request.Request(
        wheel["url"], headers={"User-Agent": _get_user_agent()})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read()
    expected_sha256 = str(
        (wheel.get("digests") or {}).get("sha256") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise RuntimeError(f"PyPI did not provide a valid SHA-256 for {name}")
    actual_sha256 = hashlib.sha256(data).hexdigest()
    if actual_sha256 != expected_sha256:
        raise RuntimeError(f"SHA-256 mismatch while downloading {name}")
    created = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            root = os.path.abspath(_target)
            for member in archive.namelist():
                path = os.path.abspath(os.path.join(root, member))
                try:
                    inside_target = os.path.commonpath((root, path)) == root
                except ValueError:
                    inside_target = False
                if not inside_target:
                    continue
                if not os.path.exists(path):
                    created.append(path)
                archive.extract(member, root)
        for requirement in info.get("info", {}).get("requires_dist") or []:
            spec_part, _, marker = requirement.partition(";")
            if _marker_ok(marker.strip()):
                _install_one(spec_part, depth + 1)
    except Exception:
        _discard(created)
        raise


def missing(requirements) -> list:
    if not _target or not requirements:
        return []
    result = []
    for spec in requirements:
        name, specifier = _requirement_parts(str(spec or ""))
        if name and not _installed(name, specifier):
            result.append(str(spec))
    return result


def ensure(requirements) -> list:
    if not _target or not requirements:
        return []
    errors = []
    with _lock:
        _failed.clear()
        for spec in requirements:
            try:
                _install_one(str(spec))
            except Exception as e:
                errors.append(f"{spec}: {e}")
    import importlib
    importlib.invalidate_caches()
    return errors


