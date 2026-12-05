"""Translate common Python import names to their PyPI distribution names.

Most projects use the same name for imports and distributions. This small
alias table covers well-known exceptions; unknown imports still use the
automatic name-based fallback.
"""

import re


_IMPORT_TO_DISTRIBUTION = {
    "attr": "attrs",
    "bs4": "beautifulsoup4",
    "crypto": "pycryptodome",
    "cryptodome": "pycryptodomex",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "jwt": "PyJWT",
    "pil": "Pillow",
    "serial": "pyserial",
    "sklearn": "scikit-learn",
    "win32api": "pywin32",
    "win32com": "pywin32",
    "win32con": "pywin32",
    "win32gui": "pywin32",
    "yaml": "PyYAML",
}

_REQUIREMENT_NAME = re.compile(r"^(\s*)([A-Za-z0-9][A-Za-z0-9._-]*)")


def distribution_for_import(name: str) -> str:
    return _IMPORT_TO_DISTRIBUTION.get(name.lower(), name.replace("_", "-"))


def canonicalize_requirement(spec: str) -> str:
    match = _REQUIREMENT_NAME.match(spec or "")
    if not match:
        return spec
    prefix, name = match.groups()
    distribution = _IMPORT_TO_DISTRIBUTION.get(name.lower())
    if not distribution:
        return spec
    return prefix + distribution + spec[match.end():]
