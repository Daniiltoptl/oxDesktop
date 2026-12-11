"""Makes the restored CI build tree incremental.

A fresh checkout gives every source file the current time, so Ninja treats
the whole restored `out/` tree as stale and recompiles everything (sccache
then has to preprocess every translation unit just to find its hit).

  save  <root> <manifest>  records a content hash of every source file
                           after a successful build;
  apply <root> <manifest>  before the next build, moves every file whose
                           content still matches back to an old fixed time.

Unchanged files then look older than the restored objects and Ninja skips
them; changed or new files keep the checkout time and get rebuilt. Without
a manifest `apply` does nothing, which is the old (full rebuild) behaviour.
"""

import hashlib
import json
import os
import sys

OLD_TIME = 946684800  # 2000-01-01, older than any build output.
SKIP_DIRS = {'.git', 'out', 'target', '__pycache__', 'node_modules'}


def walk(root):
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            path = os.path.join(base, name)
            if os.path.islink(path):
                continue
            yield os.path.relpath(path, root).replace('\\', '/'), path


def digest(path):
    h = hashlib.blake2b(digest_size=16)
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def save(root, manifest):
    data = {}
    for rel, path in walk(root):
        try:
            data[rel] = [os.path.getsize(path), digest(path)]
        except OSError:
            pass
    os.makedirs(os.path.dirname(manifest), exist_ok=True)
    with open(manifest, 'w', encoding='utf-8') as f:
        json.dump(data, f, separators=(',', ':'))
    print(f'[ci_source_mtimes] saved {len(data)} files')


def apply(root, manifest):
    if not os.path.exists(manifest):
        print('[ci_source_mtimes] no manifest, full rebuild')
        return
    with open(manifest, encoding='utf-8') as f:
        data = json.load(f)
    same = changed = 0
    for rel, path in walk(root):
        known = data.get(rel)
        try:
            if (known
                    and os.path.getsize(path) == known[0]
                    and digest(path) == known[1]):
                os.utime(path, (OLD_TIME, OLD_TIME))
                same += 1
            else:
                changed += 1
        except OSError:
            changed += 1
    print(f'[ci_source_mtimes] unchanged {same}, changed or new {changed}')
    output = os.environ.get('GITHUB_OUTPUT')
    if output:
        with open(output, 'a', encoding='utf-8') as f:
            f.write(f'changed={changed}\n')


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] not in ('save', 'apply'):
        sys.exit('usage: ci_source_mtimes.py save|apply <root> <manifest>')
    (save if sys.argv[1] == 'save' else apply)(sys.argv[2], sys.argv[3])
