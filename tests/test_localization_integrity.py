import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_checker():
    spec = importlib.util.spec_from_file_location(
        'check_localizations',
        ROOT / 'tools' / 'check_localizations.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_localizations_keep_their_translations():
    checker = load_checker()
    assert checker.check() == 0
