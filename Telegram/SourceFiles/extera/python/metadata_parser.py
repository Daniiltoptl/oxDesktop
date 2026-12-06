import ast
import copy
import importlib.util
import json
import math
import os
import re
import sys
import zipfile
from typing import Any, Dict, List, Optional, Set, Tuple

from package_names import distribution_for_import


class PluginMetadataError(Exception):
    pass


_METADATA_KEYS: Tuple[str, ...] = (
    "__id__",
    "__name__",
    "__description__",
    "__author__",
    "__version__",
    "__icon__",
    "__app_version__",
    "__sdk_version__",
    "__min_version__",
    "__beta__",
    "__requirements__",
    "__permissions__",
    "__isolation__",
)

PERMISSION_UI = "ui"
KNOWN_PERMISSIONS: Tuple[str, ...] = (
    PERMISSION_UI,
    "messages.read",
    "messages.send",
    "network",
    "files",
    "intents",
    "settings",
    "hooks",
    "native",
)

_ID_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,31}$")
_CORE_COLLISION_NAMES: Set[str] = {
    "sys", "os", "builtins", "_compat", "extera_host", "oxd_java", "base_plugin",
}
_MAX_STANDALONE_PLUGIN_SOURCE = 16 * 1024 * 1024

_metadata_cache: Dict[str, Tuple[Tuple[int, int], Dict[str, Any]]] = {}


def _plugin_local_modules(path: Optional[str]) -> Set[str]:
    """Return top-level module names shipped beside/in the plugin itself."""
    if not path:
        return set()
    result = set()
    try:
        if os.path.isfile(path) and zipfile.is_zipfile(path):
            with zipfile.ZipFile(path, "r") as archive:
                for name in archive.namelist():
                    if not name.endswith(".py"):
                        continue
                    parts = name.replace("\\", "/").split("/")
                    if parts[-1] == "__init__.py":
                        result.update(part for part in parts[:-1] if part and part != "__pycache__")
                    else:
                        stem = parts[-1][:-3]
                        if stem and stem != "__init__":
                            result.add(stem)
                        result.update(part for part in parts[:-1] if part and part != "__pycache__")
        else:
            parent = os.path.dirname(os.path.abspath(path))
            for name in os.listdir(parent):
                if name.endswith(".py"):
                    result.add(name[:-3])
                elif os.path.isfile(os.path.join(parent, name, "__init__.py")):
                    result.add(name)
    except OSError:
        pass
    return result


def _module_is_available(name: str) -> bool:
    if name in getattr(sys, "stdlib_module_names", ()) or name in sys.modules:
        return True
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _optional_imports(tree: ast.AST) -> Set[int]:
    """Imports protected by an ImportError handler are optional at runtime."""
    try_types = (ast.Try, getattr(ast, "TryStar", ast.Try))
    optional = set()

    def collect_eager_imports(node: ast.AST) -> None:
        # A function body is evaluated only when the function is called, so
        # its imports are not protected by the surrounding try/except at
        # definition time. Class bodies, on the other hand, execute while the
        # class is being created and remain inside the try suite.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            optional.add(id(node))
            return
        for child in ast.iter_child_nodes(node):
            collect_eager_imports(child)

    for node in ast.walk(tree):
        if not isinstance(node, try_types):
            continue
        catches_import_error = any(
            handler.type is None
            or any(
                isinstance(child, ast.Name)
                and child.id in ("ImportError", "ModuleNotFoundError")
                for child in ast.walk(handler.type))
            for handler in node.handlers)
        if not catches_import_error:
            continue
        for statement in node.body:
            collect_eager_imports(statement)
    return optional


def _inferred_requirements(
    tree: ast.AST,
    path: Optional[str] = None,
    local_modules: Optional[Set[str]] = None,
) -> List[str]:
    """Infer missing top-level imports as PyPI requirements, without a package allow-list."""
    result: List[str] = []
    if local_modules is None:
        local_modules = _plugin_local_modules(path)
    optional_imports = _optional_imports(tree)
    for node in ast.walk(tree):
        if id(node) in optional_imports:
            continue
        if isinstance(node, ast.Import):
            modules = (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            modules = (node.module or "",)
        else:
            continue
        for module in modules:
            name = module.split(".", 1)[0]
            if (not name
                    or name in local_modules
                    or _module_is_available(name)):
                continue
            # Import names usually match their PyPI project name. If they do not,
            # users can declare the distribution explicitly in plugin metadata.
            distribution = distribution_for_import(name)
            if distribution not in result:
                result.append(distribution)
    return result


def _merge_inferred_requirements(
    source: str,
    requirements: List[str],
    path: Optional[str] = None,
) -> List[str]:
    try:
        inferred = _inferred_requirements(ast.parse(source), path)
    except SyntaxError:
        return requirements
    existing = {
        distribution_for_import(
            re.split(r"[<>=!~;\[ ]", spec, 1)[0]).lower().replace("_", "-")
        for spec in requirements
    }
    for distribution in inferred:
        if distribution.lower().replace("_", "-") not in existing:
            requirements.append(distribution)
            existing.add(distribution.lower().replace("_", "-"))
    return requirements


def infer_archive_requirements(path: str, requirements: List[str]) -> List[str]:
    """Merge missing imports found in every Python source of a plugin archive."""
    try:
        with zipfile.ZipFile(path, "r") as archive:
            sources = [
                archive.read(name).decode("utf-8", errors="replace")
                for name in archive.namelist()
                if name.lower().endswith(".py") and not name.endswith("/")
            ]
    except (OSError, zipfile.BadZipFile):
        return requirements

    inferred = []
    local_modules = _plugin_local_modules(path)
    for source in sources:
        try:
            for requirement in _inferred_requirements(
                    ast.parse(source), path, local_modules):
                if requirement not in inferred:
                    inferred.append(requirement)
        except SyntaxError:
            continue
    existing = {
        distribution_for_import(
            re.split(r"[<>=!~;\[ ]", spec, 1)[0]).lower().replace("_", "-")
        for spec in requirements
    }
    for requirement in inferred:
        normalized = requirement.lower().replace("_", "-")
        if normalized not in existing:
            requirements.append(requirement)
            existing.add(normalized)
    return requirements


def _file_stat_key(path: str) -> Optional[Tuple[int, int]]:
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def read_source(path: str) -> str:
    if os.path.isfile(path) and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            for candidate in ("plugin.py", "main.py", "__init__.py"):
                if candidate in names:
                    return zf.read(candidate).decode("utf-8", errors="replace")
            for entry in names:
                if entry.endswith("/plugin.py") or entry.endswith("/main.py"):
                    return zf.read(entry).decode("utf-8", errors="replace")
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _extract_ast_constants(path: str) -> Dict[str, Any]:
    content = read_source(path)
    try:
        parsed_tree = ast.parse(content, filename=path)
    except SyntaxError as exc:
        raise PluginMetadataError(f"plugin file {path!r} has a syntax error: {exc}") from exc
    except OSError as exc:
        raise PluginMetadataError(f"cannot read plugin file {path!r}: {exc}") from exc

    extracted: Dict[str, Any] = {}
    for stmt in parsed_tree.body:
        target_name: Optional[str] = None
        val_node: Optional[ast.AST] = None

        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            target_name = stmt.targets[0].id
            val_node = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            target_name = stmt.target.id
            val_node = stmt.value

        if not target_name or target_name not in _METADATA_KEYS or target_name in extracted:
            continue

        try:
            extracted[target_name] = ast.literal_eval(val_node)
        except (ValueError, SyntaxError, TypeError, MemoryError):
            pass

    return extracted


def _validate_plugin_id(plugin_id: Any) -> str:
    if plugin_id is None:
        raise PluginMetadataError("plugin metadata is missing the required __id__ constant")
    if not isinstance(plugin_id, str):
        raise PluginMetadataError(f"__id__ must be a string, got {type(plugin_id).__name__}")
    if not _ID_PATTERN.match(plugin_id):
        raise PluginMetadataError(
            f"invalid __id__ {plugin_id!r}: must be 2-32 characters, start with a letter "
            "and contain only Latin letters, digits, '_' or '-'"
        )
    if plugin_id in _CORE_COLLISION_NAMES:
        raise PluginMetadataError(f"__id__ {plugin_id!r} collides with a critical core module name")
    return plugin_id


def _tokenize_list_string(text: str) -> List[str]:
    results: List[str] = []
    for item in text.replace("\n", ",").split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        if results and cleaned[0] in "<>=!~":
            results[-1] = f"{results[-1]},{cleaned}"
        else:
            results.append(cleaned)
    return results


def _normalize_requirements(value: Any) -> List[str]:
    """Normalize plugin dependency metadata into PEP 508 requirement strings.

    Metadata commonly uses a list or a comma/newline separated string. Elyx
    manifests also use a mapping from distribution name to version constraint,
    for example ``{"requests": ">=2.31"}``.
    """
    if isinstance(value, str):
        items = _tokenize_list_string(value)
    elif isinstance(value, dict):
        items = []
        for raw_name, raw_constraint in value.items():
            if not isinstance(raw_name, str):
                continue
            name = raw_name.strip()
            if not name or raw_constraint is False:
                continue
            if raw_constraint is None or raw_constraint is True:
                items.append(name)
            elif isinstance(raw_constraint, str):
                constraint = raw_constraint.strip()
                if not constraint:
                    items.append(name)
                elif constraint.startswith(("<", ">", "=", "!", "~", "[")):
                    items.append(name + constraint)
                else:
                    # A bare version in a name -> version mapping means an
                    # exact pin; explicit PEP 440 operators stay untouched.
                    items.append(name + "==" + constraint)
            elif (isinstance(raw_constraint, (int, float))
                    and not isinstance(raw_constraint, bool)
                    and (isinstance(raw_constraint, int)
                         or math.isfinite(raw_constraint))):
                items.append(name + "==" + str(raw_constraint))
    elif isinstance(value, (list, tuple, set, frozenset)):
        items = [item.strip() for item in value
                 if isinstance(item, str) and item.strip()]
    else:
        items = []

    result = []
    seen = set()
    for item in items:
        normalized = re.sub(r"[-_.]+", "-", item).lower()
        if normalized and normalized not in seen:
            result.append(item)
            seen.add(normalized)
    return result


def _validate_permissions(declared: Any) -> List[str]:
    items = _tokenize_list_string(declared) if isinstance(declared, str) else declared
    if not isinstance(items, (list, tuple, set, frozenset)):
        raise PluginMetadataError("__permissions__ must be a list of permission keys")

    verified: List[str] = []
    for perm in items:
        if not isinstance(perm, str):
            raise PluginMetadataError(f"__permissions__ entries must be strings, got {type(perm).__name__}")
        perm_key = perm.strip()
        if perm_key not in KNOWN_PERMISSIONS:
            raise PluginMetadataError(
                f"unknown permission {perm!r} in __permissions__; known keys: {', '.join(KNOWN_PERMISSIONS)}"
            )
        if perm_key not in verified:
            verified.append(perm_key)
    return verified


def _read_metadata_direct(path: str) -> Dict[str, Any]:
    try:
        import oxd_elyx
        is_elyx = oxd_elyx.is_elyx(path)
    except Exception:
        is_elyx = str(path).lower().endswith((".elyx", ".eaf", ".elyx.zip", ".eaf.zip"))
    if is_elyx:
        try:
            import oxd_elyx
            meta = oxd_elyx.read_meta(path)
            meta["requirements"] = infer_archive_requirements(
                path, list(meta.get("requirements") or []))
            return meta
        except Exception as exc:
            extension = oxd_elyx.canonical_extension(path)
            raise PluginMetadataError(
                f"invalid {extension} plugin archive: {exc}") from exc

    is_archive_file = os.path.isfile(path) and zipfile.is_zipfile(path)
    if (str(path).lower().endswith(".py") and not is_archive_file
            and os.path.getsize(path) > _MAX_STANDALONE_PLUGIN_SOURCE):
        raise PluginMetadataError("standalone Python plugin exceeds the source size limit")
    if is_archive_file:
        try:
            with zipfile.ZipFile(path, "r") as zf:
                if "metadata.json" in zf.namelist():
                    raw_json = zf.read("metadata.json").decode("utf-8", errors="replace")
                    json_data = json.loads(raw_json)
                    valid_id = _validate_plugin_id(json_data.get("id"))
                    has_perms = json_data.get("permissions") is not None
                    raw_requirements = _normalize_requirements(
                        json_data.get("requirements", []))
                    return {
                        "id": valid_id,
                        "name": json_data.get("name") or valid_id,
                        "description": json_data.get("description", ""),
                        "author": json_data.get("author", ""),
                        "version": str(json_data.get("version", "1.0")),
                        "icon": json_data.get("icon"),
                        "app_version": json_data.get("app_version"),
                        "sdk_version": json_data.get("sdk_version"),
                        "beta": bool(json_data.get("beta", False)),
                        "requirements": infer_archive_requirements(
                            path, [str(x) for x in raw_requirements]),
                        "permissions": _validate_permissions(json_data.get("permissions", [])),
                        "permissions_declared": has_perms,
                        "isolation": json_data.get("isolation"),
                        "is_archive": True,
                    }
        except Exception:
            pass

    constants = _extract_ast_constants(path)
    plugin_id = _validate_plugin_id(constants.get("__id__"))
    name = constants.get("__name__")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        name = plugin_id

    version = constants.get("__version__", "1.0")
    if not isinstance(version, str):
        version = str(version)

    app_ver: Optional[str] = constants.get("__app_version__")
    min_ver = constants.get("__min_version__")
    if app_ver is None and min_ver is not None:
        app_ver = f">={min_ver}"

    reqs = _normalize_requirements(constants.get("__requirements__") or [])

    declared_perms = "__permissions__" in constants
    perms: List[str] = []
    if declared_perms:
        try:
            perms = _validate_permissions(constants.get("__permissions__") or [])
        except PluginMetadataError:
            perms = []

    requirements = list(reqs)
    if is_archive_file:
        requirements = infer_archive_requirements(path, requirements)
    else:
        requirements = _merge_inferred_requirements(
            read_source(path), requirements, path)

    return {
        "id": plugin_id,
        "name": name if name else plugin_id,
        "description": constants.get("__description__") or "",
        "author": constants.get("__author__") or "",
        "version": version,
        "icon": constants.get("__icon__"),
        "app_version": app_ver,
        "sdk_version": constants.get("__sdk_version__"),
        "beta": bool(constants.get("__beta__", False)),
        "requirements": requirements,
        "permissions": perms,
        "permissions_declared": declared_perms,
        "isolation": constants.get("__isolation__"),
        "is_archive": is_archive_file,
    }


def read_metadata(path: str) -> Dict[str, Any]:
    key = _file_stat_key(path)
    cached_entry = _metadata_cache.get(path)
    if key is not None and cached_entry is not None and cached_entry[0] == key:
        return copy.deepcopy(cached_entry[1])

    meta = _read_metadata_direct(path)
    if key is not None:
        _metadata_cache[path] = (key, copy.deepcopy(meta))
    return meta
