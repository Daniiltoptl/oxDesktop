"""Tests for the plugin settings descriptor bridge (indices, callbacks, values).

Run with the client's embedded Python (3.11):

    python tests/test_plugin_settings.py
"""

import json
import os
import shutil
import sys
import tempfile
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

import plugin_settings
import extera_host
from ui import settings as ui_settings


class FakeInstance:
    def __init__(self, items):
        self._items = items

    def create_settings(self):
        return self._items


class PluginSettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="oxd_settings_")
        self.addCleanup(shutil.rmtree, self.root, True)
        plugin_settings.configure(self.root)
        plugin_settings.invalidate()
        extera_host._records.clear()
        self.clicks = []
        self.changes = []
        self.source = os.path.join(self.root, "settings_test.plugin")
        with open(self.source, "w", encoding="utf-8") as handle:
            handle.write('__id__ = "settings_test"\n')
        self.record = extera_host.Record(
            self.source, {"id": "settings_test"})
        self.record.instance = FakeInstance(self.build_items())
        extera_host._records["settings_test"] = self.record
        extera_host.SETTINGS_DIR = self.root

    def build_items(self):
        button = ui_settings.Button(
            text="Press me", on_click=lambda view=None: self.clicks.append(1))
        switch = ui_settings.Switch(
            key="enabled", text="Enabled", default=False,
            on_change=lambda value: self.changes.append(value))
        selector = ui_settings.Selector(
            key="mode", text="Mode", default="asc",
            options={"asc": "Ascending", "desc": "Descending"},
            on_change=lambda value: self.changes.append(value))
        return [
            ui_settings.Header("General"),
            button,
            ui_settings.Category("Advanced", items=[
                switch,
                selector,
            ]),
            ui_settings.Divider(),
        ]

    def descriptors(self):
        return extera_host._settings_items("settings_test")

    def test_descriptor_indices_match_flattened_items(self):
        items = self.descriptors()
        kinds = [item["kind"] for item in items]
        self.assertEqual(
            kinds, ["header", "text", "header", "switch", "selector", "divider"])
        self.assertEqual([item["index"] for item in items], [0, 1, 2, 3, 4, 5])

    def test_button_callback_fires_once(self):
        items = self.descriptors()
        button = next(item for item in items if item["kind"] == "text")
        self.assertTrue(extera_host._setting_click({
            "id": "settings_test",
            "index": button["index"],
        }))
        self.assertEqual(self.clicks, [1])
        self.assertEqual(len(self.clicks), 1)

    def test_switch_change_is_stored_and_notified(self):
        items = self.descriptors()
        switch = next(item for item in items if item["kind"] == "switch")
        self.assertTrue(extera_host._setting_changed({
            "id": "settings_test",
            "index": switch["index"],
            "value": True,
        }))
        self.assertEqual(plugin_settings.get_setting(
            "settings_test", "enabled", False), True)
        self.assertEqual(self.changes, [True])

    def test_selector_index_maps_to_plugin_value(self):
        items = self.descriptors()
        selector = next(item for item in items if item["kind"] == "selector")
        self.assertEqual(selector["value"], 0)
        self.assertTrue(extera_host._setting_changed({
            "id": "settings_test",
            "index": selector["index"],
            "value": 1,
        }))
        self.assertEqual(plugin_settings.get_setting(
            "settings_test", "mode", "asc"), "desc")
        self.assertEqual(self.changes[-1], "desc")
        reopened = [
            item for item in self.descriptors()
            if item["kind"] == "selector"
        ][0]
        self.assertEqual(reopened["value"], 1)

    def test_callback_index_does_not_leak_after_reload(self):
        self.descriptors()
        before = next(
            item for item in self.descriptors() if item["kind"] == "text")
        self.record.instance = FakeInstance(self.build_items())
        self.clicks.clear()
        extera_host._setting_click({
            "id": "settings_test",
            "index": before["index"],
        })
        self.assertEqual(self.clicks, [1])


class SubpageAndCustomTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="oxd_settings_sub_")
        self.addCleanup(shutil.rmtree, self.root, True)
        plugin_settings.configure(self.root)
        plugin_settings.invalidate()
        extera_host._records.clear()
        ui_settings._registered.clear()
        self.events = []
        source = os.path.join(self.root, "sub_test.plugin")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write('__id__ = "sub_test"\n')
        record = extera_host.Record(source, {"id": "sub_test"})
        record.instance = FakeInstance(self.build_items())
        extera_host._records["sub_test"] = record
        extera_host.SETTINGS_DIR = self.root

    def build_items(self):
        inner = ui_settings.Switch(
            key="inner", text="Inner",
            on_change=lambda value: self.events.append(("inner", value)))
        deeper = ui_settings.Text(
            text="Deeper",
            create_sub_fragment=lambda: [ui_settings.Text(
                text="Leaf",
                on_click=lambda view=None: self.events.append("leaf"))])
        return [
            ui_settings.Text(
                text="Playlists",
                create_sub_fragment=lambda: [inner, deeper]),
            ui_settings.Custom(
                factory_args=("Custom row",),
                on_click=lambda view=None: self.events.append("custom")),
            ui_settings.Custom(view=object()),
        ]

    def test_subpage_row_opens_its_items(self):
        root = extera_host._settings_items("sub_test")
        self.assertEqual(root[0]["kind"], "text")
        self.assertTrue(root[0]["subpage"])
        self.assertTrue(root[0]["clickable"])
        result = extera_host._setting_click({"id": "sub_test", "index": 0})
        self.assertEqual(result, {"page": "/0"})
        page = extera_host._settings_items("sub_test", "/0")
        self.assertEqual([item["kind"] for item in page], ["switch", "text"])
        self.assertTrue(extera_host._setting_changed({
            "id": "sub_test", "page": "/0", "index": 0, "value": True}))
        self.assertEqual(self.events, [("inner", True)])
        self.assertEqual(plugin_settings.get_setting(
            "sub_test", "inner", False), True)

    def test_nested_subpage_resolves_without_parent_box(self):
        leaf = extera_host._settings_items("sub_test", "/0/1")
        self.assertEqual([item["text"] for item in leaf], ["Leaf"])
        self.assertTrue(extera_host._setting_click({
            "id": "sub_test", "page": "/0/1", "index": 0}))
        self.assertEqual(self.events, ["leaf"])

    def test_custom_rows(self):
        root = extera_host._settings_items("sub_test")
        self.assertEqual(root[1]["kind"], "text")
        self.assertEqual(root[1]["text"], "Custom row")
        self.assertTrue(extera_host._setting_click({"id": "sub_test", "index": 1}))
        self.assertEqual(self.events, ["custom"])
        self.assertEqual(root[2]["kind"], "unsupported")


class HostileSettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="oxd_settings_bad_")
        self.addCleanup(shutil.rmtree, self.root, True)
        plugin_settings.configure(self.root)
        plugin_settings.invalidate()
        extera_host._records.clear()
        ui_settings._registered.clear()
        extera_host.SETTINGS_DIR = self.root

    def install(self, factory):
        source = os.path.join(self.root, "bad.plugin")
        with open(source, "w", encoding="utf-8") as handle:
            handle.write('__id__ = "bad"\n')
        record = extera_host.Record(source, {"id": "bad"})

        class Instance:
            def create_settings(self):
                return factory()
        record.instance = Instance()
        extera_host._records["bad"] = record
        return record

    def test_endless_iterator_is_capped(self):
        import itertools
        self.install(lambda: (ui_settings.Text(text=str(i)) for i in itertools.count()))
        rows = extera_host._settings_items("bad")
        self.assertEqual(len(rows), ui_settings.MAX_SETTINGS_ITEMS)

    def test_broken_row_and_odd_values_do_not_break_page(self):
        class Broken:
            def __getattr__(self, name):
                raise RuntimeError("java view")
        self.install(lambda: [
            Broken(),
            ui_settings.Text(text=object()),
            ui_settings.Switch(key="ok", text="Ok"),
        ])
        rows = extera_host._settings_items("bad")
        json.dumps(rows)
        self.assertEqual(rows[-1]["kind"], "switch")
        self.assertIsNone(extera_host._records["bad"].error)


class ResourcesTests(unittest.TestCase):
    def test_get_identifier_round_trips(self):
        import _compat
        resources = _compat._Context("applicationContext").getResources()
        first = resources.getIdentifier("msg_settings", "drawable", "org.telegram.messenger")
        self.assertNotEqual(first, 0)
        self.assertEqual(first, resources.getIdentifier("msg_settings", "drawable"))
        self.assertEqual(resources.getResourceEntryName(first), "msg_settings")
        self.assertEqual(resources.getIdentifier("", "drawable"), 0)
        self.assertGreater(resources.getDisplayMetrics().density, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
