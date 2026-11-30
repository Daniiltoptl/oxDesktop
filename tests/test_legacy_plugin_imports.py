import importlib
import importlib.machinery
from pathlib import Path
import sys
import types
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Telegram/SourceFiles/extera/python"))
import legacy_plugin_api


class LegacyImportsTest(unittest.TestCase):
    def test_alias_preserves_canonical_identity_and_metadata(self):
        canonical_name = "oxd_java"
        legacy_name = legacy_plugin_api._LEGACY_PREFIX + "java"
        previous = {name: sys.modules.get(name) for name in (canonical_name, legacy_name)}
        module = types.ModuleType(canonical_name)
        module.__spec__ = importlib.machinery.ModuleSpec(canonical_name, loader=None)
        module.marker = object()
        try:
            sys.modules[canonical_name] = module
            sys.modules.pop(legacy_name, None)
            legacy_plugin_api.install()
            alias = importlib.import_module(legacy_name)
            self.assertIs(alias, module)
            self.assertIs(alias.marker, module.marker)
            self.assertEqual(module.__spec__.name, canonical_name)
            alias.language = "es"
            self.assertEqual(module.language, "es")
        finally:
            for name, old in previous.items():
                if old is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = old

    def test_unrelated_names_are_not_redirected(self):
        finder = legacy_plugin_api._LegacyFinder()
        self.assertIsNone(finder.find_spec(legacy_plugin_api._LEGACY_PREFIX + "third_party"))
        self.assertIsNone(finder.find_spec("hexdigest"))


if __name__ == "__main__":
    unittest.main()
