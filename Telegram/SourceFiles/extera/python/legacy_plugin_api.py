"""Import-only migration for plugins authored against the former SDK prefix."""

import importlib
import importlib.abc
import importlib.util
import sys

# Keep the old spelling confined to this compatibility boundary.
_LEGACY_PREFIX = "exd_"
_MODULES = frozenset(("android", "elyx", "java", "picker", "porter", "runtime", "sandbox"))


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, canonical):
        self.canonical = canonical

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        # Swap the temporary alias module, preserving canonical module identity,
        # global state, and import metadata.
        sys.modules[module.__name__] = importlib.import_module(self.canonical)


class _LegacyFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if path is not None or not fullname.startswith(_LEGACY_PREFIX):
            return None
        suffix = fullname[len(_LEGACY_PREFIX):]
        if suffix not in _MODULES:
            return None
        return importlib.util.spec_from_loader(fullname, _AliasLoader("oxd_" + suffix))


def install():
    if not any(isinstance(finder, _LegacyFinder) for finder in sys.meta_path):
        sys.meta_path.insert(0, _LegacyFinder())
