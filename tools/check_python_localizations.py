#!/usr/bin/env python3
"""Validate the plugin runtime's oxdesktop_python_*.strings files.

Every file must parse completely, use only keys from the English source and
keep the same {placeholders}, so oxd_i18n never formats a broken template.
"""

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
LANGS = ROOT / 'Telegram' / 'SourceFiles' / 'extera' / 'python' / 'langs'
ENTRY = re.compile(r'"((?:lng|ox)_[A-Za-z0-9_#]+)"\s*=\s*"((?:[^"\\]|\\.)*)";')
COMMENT = re.compile(r'/\*.*?\*/', re.S)
PLACEHOLDER = re.compile(r'\{([A-Za-z0-9_]*)\}')


def read(path):
    text = path.read_text(encoding='utf-8')
    rest = ENTRY.sub('', COMMENT.sub('', text)).strip()
    return dict(ENTRY.findall(text)), rest


def main():
    problems = []
    source_path = LANGS / 'oxdesktop_python_en.strings'
    if not source_path.is_file():
        print(f'missing English source: {source_path}')
        return 1
    source, rest = read(source_path)
    if rest:
        problems.append(f'{source_path.name}: unparsed text: {rest[:80]!r}')
    for path in sorted(LANGS.glob('oxdesktop_python_*.strings')):
        entries, rest = read(path)
        if rest:
            problems.append(f'{path.name}: unparsed text: {rest[:80]!r}')
        for key, value in entries.items():
            if key not in source:
                problems.append(f'{path.name}: {key} is not in the English source')
                continue
            if set(PLACEHOLDER.findall(value)) != set(PLACEHOLDER.findall(source[key])):
                problems.append(f'{path.name}: {key} placeholders differ from English')
    for problem in problems:
        print(problem)
    print(f'checked {len(list(LANGS.glob("oxdesktop_python_*.strings")))} files, '
          f'{len(source)} source keys, {len(problems)} problem(s)')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
