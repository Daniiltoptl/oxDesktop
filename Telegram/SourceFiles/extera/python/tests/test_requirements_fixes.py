"""Regression tests for the plugin requirements installer fixes.

Run with the client's embedded Python (3.11) or any Python 3.8+:

    python tests/test_requirements_fixes.py
"""

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from unittest import mock

PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PARENT not in sys.path:
    sys.path.insert(0, PARENT)

import metadata_parser
import requirements_installer


def make_wheel(dist: str, version: str = "1.0.0") -> bytes:
    module = dist.replace("-", "_")
    escaped = dist.replace("-", "_")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{module}/__init__.py", f"__version__ = {version!r}\n")
        meta = (
            "Metadata-Version: 2.1\n"
            f"Name: {dist}\n"
            f"Version: {version}\n"
        )
        archive.writestr(f"{escaped}-{version}.dist-info/METADATA", meta)
        archive.writestr(f"{escaped}-{version}.dist-info/RECORD", "")
        archive.writestr(f"{escaped}-{version}.dist-info/WHEEL",
                         "Wheel-Version: 1.0\n")
    return buffer.getvalue()


def make_pypi_json(dist: str, version: str, requires=()) -> dict:
    escaped = dist.replace("-", "_")
    return {
        "info": {"requires_dist": list(requires)},
        "urls": [{
            "filename": f"{escaped}-{version}-py3-none-any.whl",
            "url": f"https://files.invalid/{escaped}-{version}.whl",
        }],
    }


class FakeUrlOpen:
    """Minimal PyPI double: /pypi/<name>/json + wheel downloads."""

    def __init__(self, packages, wheels):
        self.packages = packages
        self.wheels = wheels
        self.requested = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.requested.append(url)
        if url.startswith("https://pypi.org/pypi/"):
            name = url.split("/")[4]
            data = self.packages.get(name)
            if data is None:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            return _Response(json.dumps(data).encode())
        if url.startswith("https://files.invalid/"):
            name = url.rsplit("/", 1)[-1].split("-1.0.0")[0]
            return _Response(self.wheels[name])
        raise AssertionError("unexpected url " + url)


class _Response:
    def __init__(self, data):
        self._data = data

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class RequirementsInstallerTests(unittest.TestCase):
    def setUp(self):
        self.target = tempfile.mkdtemp(prefix="oxd_reqs_")
        self.addCleanup(self._cleanup)
        requirements_installer.configure(self.target)
        self.packages = {}
        self.wheels = {}
        self.urlopen = FakeUrlOpen(self.packages, self.wheels)
        patcher = mock.patch("urllib.request.urlopen", self.urlopen)
        patcher.start()
        self.addCleanup(patcher.stop)
        requirements_installer.forget_failures()

    def _cleanup(self):
        if self.target in sys.path:
            sys.path.remove(self.target)
        import shutil
        shutil.rmtree(self.target, ignore_errors=True)
        requirements_installer._target = None

    def add_package(self, dist, version="1.0.0", requires=()):
        self.packages[dist] = make_pypi_json(dist, version, requires)
        self.wheels[dist.replace("-", "_")] = make_wheel(dist, version)

    def entries(self):
        return sorted(os.listdir(self.target))

    def test_installs_package_and_dependencies(self):
        self.add_package("oxd-demo-a", requires=["oxd-demo-b"])
        self.add_package("oxd-demo-b")

        self.assertEqual(
            requirements_installer.missing(["oxd-demo-a"]), ["oxd-demo-a"])
        self.assertEqual(requirements_installer.ensure(["oxd-demo-a"]), [])
        self.assertEqual(requirements_installer.missing(["oxd-demo-a"]), [])
        self.assertTrue(os.path.isdir(os.path.join(self.target, "oxd_demo_a")))
        self.assertTrue(os.path.isdir(os.path.join(self.target, "oxd_demo_b")))
        self.assertTrue(any(
            e.endswith(".dist-info") for e in self.entries()))

    def test_failed_dependency_rolls_back_partial_install(self):
        self.add_package("oxd-demo-a", requires=["oxd-demo-missing"])
        before = self.entries()

        errors = requirements_installer.ensure(["oxd-demo-a"])

        self.assertTrue(errors, "missing dependency must surface an error")
        self.assertEqual(self.entries(), before,
                         "partially extracted files must be rolled back")
        self.assertNotIn("oxd_demo_a", self.entries())

    def test_retry_after_failure_works(self):
        self.add_package("oxd-demo-a", requires=["oxd-demo-b"])

        first = requirements_installer.ensure(["oxd-demo-a"])
        self.assertTrue(first)
        self.assertIn("oxd-demo-a", requirements_installer.missing(["oxd-demo-a"]))

        self.add_package("oxd-demo-b")
        requirements_installer.forget_failures()
        second = requirements_installer.ensure(["oxd-demo-a"])
        self.assertEqual(second, [])
        self.assertEqual(requirements_installer.missing(["oxd-demo-a"]), [])

    def test_missing_ignores_stale_failure_cache(self):
        self.add_package("oxd-demo-a")
        requirements_installer._failed["oxd-demo-a"] = "stale failure"
        self.addCleanup(requirements_installer.forget_failures)
        self.assertEqual(
            requirements_installer.missing(["oxd-demo-a"]), ["oxd-demo-a"])

    def test_empty_and_unconfigured_are_noops(self):
        self.assertEqual(requirements_installer.missing([]), [])
        self.assertEqual(requirements_installer.ensure([]), [])
        requirements_installer._target = None
        self.assertEqual(requirements_installer.missing(["oxd-demo-a"]), [])
        self.assertEqual(requirements_installer.ensure(["oxd-demo-a"]), [])


class MetadataParserTests(unittest.TestCase):
    def read_archive(self, requirements):
        fd, path = tempfile.mkstemp(suffix=".plugin")
        os.close(fd)
        self.addCleanup(os.remove, path)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("metadata.json", json.dumps({
                "id": "req_test",
                "name": "Req Test",
                "requirements": requirements,
            }))
            archive.writestr("plugin.py", "print('ok')\n")
        return metadata_parser.read_metadata(path)["requirements"]

    def test_list_requirements_are_kept(self):
        self.assertEqual(self.read_archive(["bs4"]), ["bs4"])

    def test_string_requirements_are_tokenized(self):
        self.assertEqual(self.read_archive("bs4"), ["bs4"])
        self.assertEqual(
            self.read_archive("beautifulsoup4, requests>=2.31"),
            ["beautifulsoup4", "requests>=2.31"])

    def test_requirements_with_version_markers_are_tokenized(self):
        self.assertEqual(
            self.read_archive("beautifulsoup4, requests >= 2.31"),
            ["beautifulsoup4", "requests >= 2.31"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
