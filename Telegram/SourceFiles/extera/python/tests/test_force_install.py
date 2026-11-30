"""Tests for the forced ("install anyway") plugin install bypass and retries.

Run with the client's embedded Python (3.11):

    python tests/test_force_install.py
"""

import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest

PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PARENT not in sys.path:
    sys.path.insert(0, PARENT)

_fake = types.ModuleType("_extera")
_fake.log = lambda message: None
_fake.plugins_changed = lambda: None
_fake.run_on_main = lambda callback, delay: callback()
_fake.settings_changed = lambda plugin_id: None
_fake.toast = lambda message: None
sys.modules.setdefault("_extera", _fake)

import requirements_installer
import extera_host


PLUGIN_SOURCE = '''__id__ = "force_test"
__name__ = "Force Test"
__description__ = "Forced install test plugin"
__version__ = "1.0.0"
__permissions__ = []
'''


class ForcedInstallTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="oxd_force_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.plugins = os.path.join(self.root, "plugins")
        self.settings = os.path.join(self.root, "settings")
        os.makedirs(self.plugins)
        os.makedirs(self.settings)
        self.source = os.path.join(self.root, "force_test.plugin")
        with open(self.source, "w", encoding="utf-8") as handle:
            handle.write(PLUGIN_SOURCE)

        self._saved = (
            extera_host.PLUGINS_DIR,
            extera_host.SETTINGS_DIR,
            extera_host._safe_mode,
            extera_host._unknown_allowed,
            dict(extera_host._records),
        )
        extera_host.PLUGINS_DIR = self.plugins
        extera_host.SETTINGS_DIR = self.settings
        extera_host._safe_mode = False
        extera_host._unknown_allowed = False
        extera_host._records.clear()
        extera_host._forced_cache = None
        extera_host._trusted_cache = None

        self._saved_requirements = (
            requirements_installer.ensure,
            requirements_installer.forget_failures,
        )

    def tearDown(self):
        (extera_host.PLUGINS_DIR,
         extera_host.SETTINGS_DIR,
         extera_host._safe_mode,
         extera_host._unknown_allowed,
         records) = self._saved
        extera_host._records.clear()
        extera_host._records.update(records)
        extera_host._forced_cache = None
        extera_host._trusted_cache = None
        (requirements_installer.ensure,
         requirements_installer.forget_failures) = self._saved_requirements

    def record(self, **capabilities):
        record = extera_host.Record(self.source, {"id": "force_test"})
        record.capabilities = capabilities
        return record

    def test_obfuscated_plugin_is_blocked_by_default(self):
        record = self.record(obfuscation=["exec"])
        self.assertEqual(extera_host._blocked_reason(record), "OBFUSCATED")

    def test_forced_hash_bypasses_obfuscation(self):
        record = self.record(obfuscation=["exec"])
        digest = extera_host.file_sha256(self.source)
        extera_host._add_forced(digest)
        self.assertIsNone(extera_host._blocked_reason(record))

    def test_safe_mode_ignores_forced_hash(self):
        record = self.record(obfuscation=["exec"])
        extera_host._add_forced(extera_host.file_sha256(self.source))
        extera_host._safe_mode = True
        self.assertEqual(extera_host._blocked_reason(record), "OBFUSCATED")

    def test_forced_flag_is_persisted(self):
        digest = extera_host.file_sha256(self.source)
        extera_host._add_forced(digest)
        extera_host._forced_cache = None
        self.assertIn(digest, extera_host._forced_hashes())
        self.assertTrue(os.path.isfile(os.path.join(
            self.settings, "_forced.json")))

    def test_force_install_copies_plugin_and_trusts_it(self):
        info = extera_host._force_install({"path": self.source})
        installed = os.path.join(self.plugins, "force_test.plugin")
        self.assertTrue(os.path.isfile(installed))
        self.assertEqual(info.get("id"), "force_test")
        digest = extera_host.file_sha256(self.source)
        self.assertIn(digest, extera_host._forced_hashes())
        self.assertTrue(extera_host.is_trusted_file(installed))

    def _run_requirements(self, record, requirements, problems):
        calls = []

        def ensure(items):
            calls.append(list(items))
            return list(problems.pop(0))

        requirements_installer.ensure = ensure
        requirements_installer.forget_failures = lambda: None
        extera_host._records[record.id] = record
        extera_host._install_requirements(record, requirements)
        deadline = time.time() + 5
        while time.time() < deadline:
            alive = any(
                thread.name == "oxd-requirements" and thread.is_alive()
                for thread in threading.enumerate())
            if not alive and not record.installing:
                break
            time.sleep(0.01)
        self.assertFalse(record.installing, "installer thread did not finish")
        return calls

    def test_failed_requirements_stay_retryable(self):
        record = self.record()
        self._run_requirements(record, ["bs4"], [["bs4: network down"]])
        self.assertFalse(record.requirements_done)
        self.assertIn("Requirements installation failed", record.error or "")

        self._run_requirements(record, ["bs4"], [[]])
        self.assertTrue(record.requirements_done)
        self.assertNotIn(
            "Requirements installation failed", record.error or "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
