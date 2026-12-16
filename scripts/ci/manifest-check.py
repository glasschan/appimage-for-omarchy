#!/usr/bin/env python3
"""Shared CI/release manifest, repo-hygiene and runtime-size gate.

Usage:
  python3 scripts/ci/manifest-check.py [all|manifest|size]

`manifest` validates manifest.json, entry points, plugin id, the no-symlink
and no-bytecode rules, backend GPL-3.0 attribution headers and required
license files. `size` enforces the PRD §2 runtime file-set budget (< 1MB)
using the explicit whitelist of shipped files. `all` (the default) runs both.
Both workflows call this script rather than duplicating the checks inline.

Dependency-free by design: Python 3 stdlib only.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def check_manifest_and_hygiene():
    errors = []

    with open(ROOT / 'manifest.json', encoding='utf-8') as f:
        manifest = json.load(f)
    for key in ('schemaVersion', 'id', 'name', 'version', 'kinds',
                'entryPoints'):
        if key not in manifest:
            errors.append(f'manifest.json: missing required key {key!r}')

    for role, rel in manifest.get('entryPoints', {}).items():
        if os.path.isabs(rel) or '..' in rel.split('/'):
            errors.append(
                f'entryPoints.{role}: {rel!r} must be a relative path '
                'inside the repo')
            continue
        if not (ROOT / rel).is_file():
            errors.append(f'entryPoints.{role}: {rel!r} does not exist')
            continue
        parent, base = os.path.split(rel)
        parent_dir = ROOT / parent if parent else ROOT
        if base not in os.listdir(parent_dir):
            errors.append(
                f'entryPoints.{role}: {rel!r} filename case does not match '
                'the file on disk')

    plugin_id = manifest.get('id', '')
    if plugin_id != 'io.github.glasschan.appimage':
        errors.append(
            'manifest id: expected io.github.glasschan.appimage, got '
            f'{plugin_id!r}')
    if plugin_id.startswith('omarchy.'):
        errors.append(
            f'manifest id: {plugin_id!r} must not use the reserved '
            'omarchy.* prefix')

    for root, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d != '.git']
        for name in list(dirs) + files:
            path = Path(root) / name
            if path.is_symlink():
                errors.append(
                    f'symlink in repo: {path.relative_to(ROOT)}')

    tracked = subprocess.run(
        ['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True,
        check=True).stdout.splitlines()
    for path in tracked:
        if '__pycache__' in path.split('/') or path.endswith('.pyc'):
            errors.append(f'bytecode tracked in git: {path}')

    backend = ROOT / 'backend'
    for root, dirs, files in os.walk(backend):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for name in files:
            if not name.endswith('.py'):
                continue
            path = Path(root) / name
            with open(path, encoding='utf-8') as f:
                head = f.read(512)
            if 'GPL-3.0' not in head:
                errors.append(
                    f'{path.relative_to(ROOT)}: missing GPL-3.0 '
                    'attribution header')

    for path in ('LICENSE', 'icons/LICENSE-TABLER.md'):
        if not (ROOT / path).is_file():
            errors.append(f'missing required file: {path}')

    if errors:
        print('\n'.join(f'- {e}' for e in errors))
        sys.exit(1)
    print('manifest and hygiene checks passed')


def check_runtime_size():
    # Runtime whitelist — the plugin's entire shipped file set
    # (manifest, root QML, README/LICENSE, lib/, icons/, backend).
    # Dev-only files (pyproject.toml, .editorconfig, tests, scripts, docs,
    # REVIEW.md) are intentionally outside it and excluded from releases.
    paths = ['manifest.json', 'README.md', 'LICENSE', 'backend/main.py']
    paths += [n for n in os.listdir(ROOT)
              if n.endswith('.qml') and (ROOT / n).is_file()]
    for d in ('lib', 'icons', 'backend/omarchy_appimage'):
        for root, dirs, files in os.walk(ROOT / d):
            dirs[:] = [x for x in dirs if x != '__pycache__']
            for name in files:
                path = Path(root) / name
                paths.append(str(path.relative_to(ROOT)))

    total = 0
    for p in paths:
        path = ROOT / p
        if not path.is_file():
            print(f'whitelist entry missing from checkout: {p}')
            sys.exit(1)
        total += path.stat().st_size

    budget = 1024 * 1024
    print(f'runtime size: {total} bytes ({total / 1024:.0f} KiB), '
          f'budget: {budget} bytes')
    if total >= budget:
        print('SIZE BUDGET EXCEEDED (PRD §2: plugin body < 1MB)')
        sys.exit(1)
    print('size budget OK')


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'all'
    if mode not in ('all', 'manifest', 'size'):
        print(f'usage: {sys.argv[0]} [all|manifest|size]', file=sys.stderr)
        sys.exit(2)
    if mode in ('all', 'manifest'):
        check_manifest_and_hygiene()
    if mode in ('all', 'size'):
        check_runtime_size()


if __name__ == '__main__':
    main()
