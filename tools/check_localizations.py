#!/usr/bin/env python3
"""Fail when a localized oxDesktop strings file loses its translations.

Crowdin exports the English source string for every missing translation, so one
bad export can silently replace the Russian, Spanish, Belarusian or Ukrainian
files with English text. This guard keeps that regression visible in CI.
"""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
LANGS = ROOT / 'Telegram' / 'Resources' / 'langs'
EN = LANGS / 'oxdesktop_en.strings'

# Minimum number of lines that must still carry a translated value.
THRESHOLDS = {
    'ru': 150,
    'es': 40,
    'be': 10,
    'uk': 10,
}
KIND = {
    'ru': 'cyrillic',
    'es': 'latin',
    'be': 'cyrillic',
    'uk': 'cyrillic',
}
CYRILLIC = set('АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюяІіЎўЇїЄє')

ENTRY = re.compile(r'"((?:lng|ox)_[A-Za-z0-9_#]+)"\s*=\s*"((?:[^"\\]|\\.)*)";')
PLACEHOLDER = re.compile(r'\{([A-Za-z0-9_]+)\}')


def read_entries(path: pathlib.Path) -> dict[str, str]:
    text = path.read_text(encoding='utf-8')
    return {m.group(1): m.group(2) for m in ENTRY.finditer(text)}


def translated_lines(path: pathlib.Path, kind: str) -> int:
    result = 0
    for line in path.read_text(encoding='utf-8').splitlines():
        if kind == 'cyrillic':
            if any(c in CYRILLIC for c in line):
                result += 1
        elif any(ord(c) > 127 for c in line):
            result += 1
    return result


def placeholders(value: str) -> set[str]:
    return set(PLACEHOLDER.findall(value))


def check() -> int:
    problems: list[str] = []
    if not EN.is_file():
        problems.append(f'missing English source: {EN}')
        english: dict[str, str] = {}
    else:
        english = read_entries(EN)

    for code, minimum in THRESHOLDS.items():
        path = LANGS / f'oxdesktop_{code}.strings'
        if not path.is_file():
            problems.append(f'missing localization: {path.name}')
            continue
        translated = translated_lines(path, KIND[code])
        if translated < minimum:
            problems.append(
                f'{path.name}: only {translated} translated lines '
                f'(expected at least {minimum}); Crowdin likely exported the '
                'English source strings')

        entries = read_entries(path)
        for key, value in entries.items():
            if key not in english:
                continue
            expected = placeholders(english[key])
            actual = placeholders(value)
            if expected != actual:
                problems.append(
                    f'{path.name}:{key}: placeholders {sorted(actual)} '
                    f'do not match English {sorted(expected)}')

    for code in THRESHOLDS:
        if code != 'ru':
            continue
        path = LANGS / f'oxdesktop_{code}.strings'
        header = path.read_text(encoding='utf-8').splitlines()[0]
        if 'English Source' in header:
            problems.append(
                f'{path.name}: header still says "English Source"; the file '
                'was overwritten by an English export')

    if problems:
        print('Localization check failed:')
        for problem in problems:
            print(' -', problem)
        return 1
    print('Localization check passed.')
    for code in THRESHOLDS:
        path = LANGS / f'oxdesktop_{code}.strings'
        print(f'  {code}: {translated_lines(path, KIND[code])} translated lines')
    return 0


if __name__ == '__main__':
    sys.exit(check())
