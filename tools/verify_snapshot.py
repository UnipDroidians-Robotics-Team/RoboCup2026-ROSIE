#!/usr/bin/env python3
"""Verify the embedded modules against the immutable source manifest."""
import hashlib
import json
from pathlib import Path
import sys


def verify(root):
    manifest = json.loads((root / 'SOURCE_MANIFEST.json').read_text())
    errors = []
    count = 0
    for module in manifest['modules']:
        directory = root / module['destination']
        expected = set()
        for record in module['files']:
            relative = Path(record['path'])
            if relative.is_absolute() or '..' in relative.parts:
                raise ValueError('Invalid manifest path')
            expected.add(relative.as_posix())
            path = directory / relative
            if path.is_symlink() or not path.is_file():
                errors.append(f'Missing or replaced file: {module["name"]}/{relative}')
                continue
            contents = path.read_bytes()
            if len(contents) != record['size'] or hashlib.sha256(contents).hexdigest() != record['sha256']:
                errors.append(f'Content changed: {module["name"]}/{relative}')
            executable = bool(path.stat().st_mode & 0o111)
            if executable != (record['mode'] == '100755'):
                errors.append(f'Executable mode changed: {module["name"]}/{relative}')
            count += 1
        actual = {p.relative_to(directory).as_posix() for p in directory.rglob('*') if p.is_file() or p.is_symlink()}
        for extra in sorted(actual - expected):
            errors.append(f'Extra source file: {module["name"]}/{extra}')
    return count, errors


def main():
    root = Path(__file__).resolve().parents[1]
    count, errors = verify(root)
    if errors:
        print('\n'.join(errors), file=sys.stderr)
        return 1
    print(f'OK: {count} source files match the recorded competition snapshot.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
