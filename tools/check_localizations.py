#!/usr/bin/env python3
"""Fail when a localized oxDesktop strings file loses its translations.

Crowdin exports the English source string for every missing translation, so one
bad export can silently replace the Russian, Spanish, Belarusian or Ukrainian
files with English text. This guard keeps that regression visible in CI.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
LANGS = ROOT / 'Telegram' / 'Resources' / 'langs'
EN = LANGS / 'oxdesktop_en.strings'

# Minimum number of entries whose value differs from English. Untranslated
# keys should be omitted and fall back to the English source.
THRESHOLDS = {
    'ru': 700,
    'es': 700,
    'be': 30,
    'uk': 30,
}
ENTRY = re.compile(r'"((?:lng|ox)_[A-Za-z0-9_#]+)"\s*=\s*"((?:[^"\\]|\\.)*)";')
PLACEHOLDER = re.compile(r'\{([A-Za-z0-9_]+)\}')
INVALID_ESCAPE = re.compile(r'\\(?![n"\\]|[uU][0-9A-Fa-f]{4})')
PLURAL_CATEGORIES = {'zero', 'one', 'two', 'few', 'many', 'other'}


def read_entries(path: pathlib.Path) -> dict[str, str]:
    text = path.read_text(encoding='utf-8')
    return {m.group(1): m.group(2) for m in ENTRY.finditer(text)}


def read_entries_at_revision(revision: str, relative_path: str) -> dict[str, str]:
    result = subprocess.run(
        ['git', 'show', f'{revision}:{relative_path}'],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
    )
    return {m.group(1): m.group(2) for m in ENTRY.finditer(result.stdout)}


def source_value_for_key(source: dict[str, str], key: str) -> str | None:
    """Return the English source value for a locale-specific plural form.

    English does not have separate `#few` or `#many` forms, but locales such
    as Russian do. Compare those translations against English `#other` while
    preserving forms that exist only in the localized file.
    """
    if key in source:
        return source[key]
    base, separator, category = key.rpartition('#')
    if separator and category in PLURAL_CATEGORIES:
        return source.get(base + '#other')
    return None


def placeholders(value: str) -> set[str]:
    return set(PLACEHOLDER.findall(value))


def check() -> int:
    problems: list[str] = []
    base_revision = os.environ.get('L10N_BASE_REF', '').strip()
    if (not base_revision
            and os.environ.get('GITHUB_ACTIONS', '').lower() == 'true'):
        problems.append(
            'L10N_BASE_REF is empty in GitHub Actions; refusing to skip '
            'the baseline comparison')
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
        entries = read_entries(path)

        if base_revision:
            relative_path = path.relative_to(ROOT).as_posix()
            try:
                base_english = read_entries_at_revision(
                    base_revision,
                    EN.relative_to(ROOT).as_posix(),
                )
                base_entries = read_entries_at_revision(
                    base_revision,
                    relative_path,
                )
            except subprocess.CalledProcessError as error:
                problems.append(
                    f'{path.name}: could not read localization baseline '
                    f'{base_revision}: {(error.stderr or "").strip() or error}'
                )
                base_english = {}
                base_entries = {}

            for key, base_value in base_entries.items():
                base_source = source_value_for_key(base_english, key)
                if base_source is None or base_value == base_source:
                    continue
                current = entries.get(key)
                if current is None:
                    problems.append(
                        f'{path.name}:{key}: removed an existing translation'
                    )
                elif (
                    (current_source := source_value_for_key(english, key)) is not None
                    and current == current_source
                    and current != base_value
                ):
                    problems.append(
                        f'{path.name}:{key}: replaced an existing translation '
                        'with English source text'
                    )

        translated = sum(
            (source := source_value_for_key(english, key)) is not None
            and value != source
            for key, value in entries.items()
        )
        if translated < minimum:
            problems.append(
                f'{path.name}: only {translated} entries differ from English '
                f'(expected at least {minimum})')

        exact_english = sum(
            (source := source_value_for_key(english, key)) is not None
            and value == source
            for key, value in entries.items()
        )
        exact_limit = max(20, len(entries) // 4)
        if exact_english > exact_limit:
            problems.append(
                f'{path.name}: {exact_english}/{len(entries)} entries are '
                'identical to English; Crowdin may have exported source text '
                'instead of leaving untranslated keys out')

        for key, value in entries.items():
            if ('\0' in value
                    or '\\0' in value
                    or re.search(r'\\[uU]0000', value)):
                problems.append(
                    f'{path.name}:{key}: null character or literal \\0 '
                    'escape in a menu string')
            invalid_escape = INVALID_ESCAPE.search(value)
            if invalid_escape:
                problems.append(
                    f'{path.name}:{key}: unsupported escape '
                    f'{invalid_escape.group(0)!r}; it may be shown literally')
            source = source_value_for_key(english, key)
            if source is None:
                continue
            expected = placeholders(source)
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
        entries = read_entries(path)
        translated = sum(
            (source := source_value_for_key(english, key)) is not None
            and value != source
            for key, value in entries.items()
        )
        print(f'  {code}: {translated}/{len(entries)} entries translated')
    return 0


if __name__ == '__main__':
    sys.exit(check())
