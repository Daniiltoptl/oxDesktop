import ast
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import urllib.request
import zipfile

from package_names import canonicalize_requirement, imports_for_distribution

_lock = threading.RLock()
_target = None
_failed = {}
_MAX_WHEEL_BYTES = 256 * 1024 * 1024
_MAX_WHEEL_ENTRIES = 20_000
_MAX_WHEEL_UNPACKED_BYTES = 512 * 1024 * 1024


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
    name, specifier, _extras, _marker = _requirement_details(spec)
    return name, specifier


def _requirement_details(spec: str):
    spec = canonicalize_requirement(str(spec or ""))
    requirement, separator, marker = spec.partition(";")
    match = _NAME_RE.match(requirement)
    if not match:
        return "", "", (), marker.strip() if separator else ""
    name = match.group(1)
    tail = requirement[match.end():].strip()
    extras = ()
    if tail.startswith("["):
        end = tail.find("]")
        if end < 0:
            return "", "", (), marker.strip() if separator else ""
        extras = tuple(dict.fromkeys(
            value.strip().lower() for value in tail[1:end].split(",")
            if value.strip()))
        tail = tail[end + 1:].strip()
    return name, tail, extras, marker.strip() if separator else ""


def _requirements_sequence(requirements):
    if isinstance(requirements, str):
        return [requirements]
    if isinstance(requirements, dict):
        result = []
        for name, constraint in requirements.items():
            if not isinstance(name, str) or not name.strip() or constraint is False:
                continue
            name = name.strip()
            if constraint is None or constraint is True or not str(constraint).strip():
                result.append(name)
            elif isinstance(constraint, str):
                constraint = constraint.strip()
                result.append(name + constraint if constraint.startswith(
                    ("<", ">", "=", "!", "~", "["))
                    else name + "==" + constraint)
            elif (isinstance(constraint, (int, float))
                    and not isinstance(constraint, bool)
                    and (isinstance(constraint, int)
                         or math.isfinite(constraint))):
                result.append(name + "==" + str(constraint))
        return result
    if isinstance(requirements, (list, tuple, set, frozenset)):
        return [value for value in requirements if isinstance(value, str)]
    return []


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


def version_satisfies(version: str, specifier: str) -> bool:
    """Public comparison helper for plugin bundle compatibility checks."""
    return _version_satisfies(version, specifier)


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


def _installed_requirements(name: str, version: str):
    try:
        from importlib import metadata
        distribution = metadata.distribution(name)
        if distribution.version == version:
            return list(distribution.requires or [])
    except Exception:
        pass
    if _target and os.path.isdir(_target):
        try:
            from importlib import metadata
            for distribution in metadata.distributions(path=[_target]):
                if (_normalize(distribution.metadata.get("Name", ""))
                        == _normalize(name)
                        and distribution.version == version):
                    return list(distribution.requires or [])
        except Exception:
            pass
    return []


def _installed(name: str, spec: str = "") -> bool:
    version = _installed_version(name)
    return version is not None and _version_satisfies(version, spec)


def wheel_score(filename: str, requires_python: str = "") -> int:
    if requires_python:
        import platform as _platform
        if not _version_satisfies(_platform.python_version(), requires_python):
            return -1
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


_wheel_score = wheel_score


def _compatible_wheels(info):
    files = [item for item in (info.get("urls") or [])
             if _wheel_score(
                 item.get("filename", ""),
                 item.get("requires_python", "")) >= 0]
    return sorted(files, key=lambda item: _wheel_score(
        item.get("filename", ""), item.get("requires_python", "")), reverse=True)


def _marker_ok(marker: str, extras=()) -> bool:
    if not marker:
        return True
    values = ("",) + tuple(dict.fromkeys(str(extra).lower() for extra in extras))
    for extra in values:
        try:
            from packaging.markers import Marker, default_environment
            environment = default_environment()
            environment["extra"] = extra
            if Marker(marker).evaluate(environment):
                return True
        except ImportError:
            if _marker_ok_without_packaging(marker, extra):
                return True
        except Exception:
            return False
    return False


_MARKER_TOKEN = re.compile(
    r'''\s*(?:(?P<string>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")'''
    r'''|(?P<operator>===|~=|==|!=|<=|>=|<|>|not\s+in\b|in\b|and\b|or\b|[()])'''
    r'''|(?P<identifier>[A-Za-z_][A-Za-z0-9_.]*))''',
    re.IGNORECASE,
)


def _marker_ok_without_packaging(marker: str, extra: str = "") -> bool:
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
        "extra": extra,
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
    root = os.path.realpath(_target) if _target else ""
    directories = set()
    for path in reversed(paths):
        try:
            absolute = os.path.abspath(path)
            try:
                inside = root and os.path.commonpath((root, absolute)) == root
            except ValueError:
                inside = False
            if not inside or absolute == root:
                continue
            if os.path.islink(absolute):
                os.remove(absolute)
            elif os.path.isdir(absolute):
                directories.add(absolute)
            elif os.path.lexists(absolute):
                os.remove(absolute)
        except OSError:
            pass
    # Remove directories only after every tracked file has been removed. The
    # path list contains only entries that did not exist before extraction.
    for path in sorted(directories, key=len, reverse=True):
        try:
            if (not os.path.islink(path)
                    and os.path.commonpath((root, os.path.realpath(path))) == root):
                os.rmdir(path)
        except (OSError, ValueError):
            pass


def _wheel_destination(root: str, member: str) -> str:
    normalized = member.replace("\\", "/")
    parts = normalized.split("/")
    if normalized.startswith("/") or ":" in normalized or ".." in parts:
        raise RuntimeError(f"wheel contains an unsafe path: {member!r}")
    path = os.path.abspath(os.path.join(root, *parts))
    try:
        inside = os.path.commonpath((root, path)) == root
        resolved_inside = os.path.commonpath((root, os.path.realpath(path))) == root
    except ValueError:
        inside = resolved_inside = False
    if not inside or not resolved_inside:
        raise RuntimeError(f"wheel path resolves outside dependency directory: {member!r}")
    current = root
    for part in os.path.relpath(path, root).split(os.sep):
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise RuntimeError(f"wheel path crosses a symbolic link: {member!r}")
    return path


def _extract_wheel(archive: zipfile.ZipFile, transaction):
    configured_root = os.path.abspath(_target)
    if os.path.islink(configured_root):
        raise RuntimeError("dependency directory is a symbolic link")
    root = os.path.realpath(configured_root)
    entries = archive.infolist()
    if len(entries) > _MAX_WHEEL_ENTRIES:
        raise RuntimeError("wheel contains more than 20,000 entries")
    declared_size = sum(entry.file_size for entry in entries if not entry.is_dir())
    if declared_size > _MAX_WHEEL_UNPACKED_BYTES:
        raise RuntimeError("wheel expands beyond the 512 MiB extraction limit")
    extracted_size = 0

    def ensure_directory(path):
        relative = os.path.relpath(path, root)
        if relative == ".":
            return
        current = root
        for part in relative.split(os.sep):
            current = os.path.join(current, part)
            if os.path.islink(current):
                raise RuntimeError("wheel extraction path crosses a symbolic link")
            if os.path.exists(current):
                if not os.path.isdir(current):
                    raise RuntimeError("wheel extraction path collides with a file")
            else:
                os.mkdir(current)
                transaction.append(current)

    for entry in entries:
        path = _wheel_destination(root, entry.filename)
        if entry.is_dir():
            ensure_directory(path)
            continue
        ensure_directory(os.path.dirname(path))
        if os.path.lexists(path):
            raise RuntimeError(
                f"wheel would overwrite an existing dependency file: {entry.filename!r}")
        transaction.append(path)
        written = 0
        with archive.open(entry, "r") as source, open(path, "xb") as destination:
            while True:
                chunk = source.read(64 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                extracted_size += len(chunk)
                if (written > entry.file_size
                        or extracted_size > _MAX_WHEEL_UNPACKED_BYTES):
                    raise RuntimeError(
                        "wheel expands beyond the 512 MiB extraction limit")
                destination.write(chunk)
        if written != entry.file_size:
            raise RuntimeError("wheel entry size does not match its directory record")


def _download_wheel(url: str, expected_sha256: str):
    """Stream a verified wheel to a bounded temporary file, not RAM."""
    expected = str(expected_sha256 or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise RuntimeError("PyPI did not provide a valid SHA-256 for the wheel")
    temporary = tempfile.TemporaryFile(mode="w+b")
    digest = hashlib.sha256()
    total = 0
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": _get_user_agent()})
        with urllib.request.urlopen(request, timeout=60) as response:
            while True:
                fallback_read = False
                try:
                    chunk = response.read(64 * 1024)
                except TypeError:
                    # Permit tiny in-memory response doubles used by the
                    # source-level regression suite; real HTTP responses
                    # always support bounded reads.
                    chunk = response.read()
                    fallback_read = True
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_WHEEL_BYTES:
                    raise RuntimeError(
                        "wheel exceeds the 256 MiB download limit")
                digest.update(chunk)
                temporary.write(chunk)
                if fallback_read or len(chunk) < 64 * 1024:
                    break
        if digest.hexdigest() != expected:
            raise RuntimeError("SHA-256 mismatch while downloading wheel")
        temporary.seek(0)
        return temporary
    except Exception:
        temporary.close()
        raise


def _install_one(spec: str, depth: int = 0, transaction=None):
    if transaction is None:
        transaction = []
    name, specifier, extras, marker = _requirement_details(spec)
    if not name:
        return
    if marker and not _marker_ok(marker):
        return
    installed = _installed_version(name)
    if installed is not None:
        if _version_satisfies(installed, specifier):
            if not extras:
                return
            info = {"info": {"requires_dist": _installed_requirements(
                name, installed)}}
            data = None
        elif specifier:
            raise RuntimeError(
                f"shared package conflict: {name} {installed or '(version unknown)'} "
                f"is installed, but {specifier} is required")
        else:
            return
    else:
        data = True
    if depth > 6:
        raise RuntimeError(f"dependency nesting limit exceeded while installing {name}")
    if name in _failed:
        raise RuntimeError(_failed[name])
    if data:
        url = f"https://pypi.org/pypi/{name}/json"
        request = urllib.request.Request(url, headers={"User-Agent": _get_user_agent()})
        with urllib.request.urlopen(request, timeout=20) as response:
            info = json.load(response)
        selected = info if _compatible_wheels(info) else None
        latest_version = str((info.get("info") or {}).get("version") or "")
        if specifier:
            try:
                versions = sorted(
                    (version for version in (info.get("releases") or {})
                     if _specifier_satisfied(version, specifier)),
                    key=_version_key,
                    reverse=True)
            except Exception as e:
                raise RuntimeError(f"cannot resolve version constraint {specifier}: {e}")
            if latest_version not in versions:
                selected = None
        if selected is None:
            if not specifier:
                versions = sorted(
                    (version for version in (info.get("releases") or {})),
                    key=_version_key,
                    reverse=True)
            # A package may have a newest release that dropped this embedded
            # Python/platform. Search recent release metadata for a compatible
            # wheel instead of failing before considering older releases.
            for version in versions[:50]:
                if version == latest_version:
                    continue
                version_url = f"https://pypi.org/pypi/{name}/{version}/json"
                version_request = urllib.request.Request(
                    version_url, headers={"User-Agent": _get_user_agent()})
                try:
                    with urllib.request.urlopen(version_request, timeout=20) as response:
                        candidate = json.load(response)
                except Exception:
                    continue
                if _compatible_wheels(candidate):
                    selected = candidate
                    break
        if selected is None:
            constraint = specifier or ""
            raise RuntimeError(
                f"no compatible wheel for {name}{constraint} in the newest 50 releases")
        info = selected
        files = _compatible_wheels(info)
        if not files:
            _failed[name] = f"no compatible wheel for {name}"
            raise RuntimeError(_failed[name])
        wheel = files[0]
        wheel_file = _download_wheel(
            wheel["url"], (wheel.get("digests") or {}).get("sha256"))
        try:
            with zipfile.ZipFile(wheel_file) as archive:
                _extract_wheel(archive, transaction)
        except Exception:
            _discard(transaction)
            raise
        finally:
            wheel_file.close()
    for requirement in info.get("info", {}).get("requires_dist") or []:
        spec_part, _, dependency_marker = requirement.partition(";")
        if _marker_ok(dependency_marker.strip(), extras):
            _install_one(spec_part, depth + 1, transaction)


def missing(requirements) -> list:
    if not _target or not requirements:
        return []
    result = []
    for spec in _requirements_sequence(requirements):
        name, specifier, _extras, marker = _requirement_details(str(spec or ""))
        if marker and not _marker_ok(marker):
            continue
        if name and (_extras or not _installed(name, specifier)):
            result.append(str(spec))
    return result


def ensure(requirements) -> list:
    if not _target or not requirements:
        return []
    errors = []
    with _lock:
        _failed.clear()
        for spec in _requirements_sequence(requirements):
            transaction = []
            try:
                _install_one(str(spec), transaction=transaction)
            except Exception as e:
                _discard(transaction)
                errors.append(f"{spec}: {e}")
    import importlib
    importlib.invalidate_caches()
    return errors


