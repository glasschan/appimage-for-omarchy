#!/bin/bash
# syntax-check.sh — shared CI/release Python & JS syntax + dev lint gate.
#
# Runs:
#   * python3 -m compileall -q backend   (Python syntax/bytecode check)
#   * node --check on lib/*.js           (QML-only .pragma/.import lines are
#                                         stripped first; the rest is plain JS)
#   * ruff check backend                 (when ruff is installed; it is
#                                         dev-only, installed in CI, and
#                                         configured in pyproject.toml)
#
# The runtime remains Python stdlib only; no third-party package is imported.
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd -- "$REPO_ROOT"

python3 -m compileall -q backend
echo "OK: python3 -m compileall -q backend"

if ! command -v node >/dev/null 2>&1; then
  echo "::error::[syntax-check] node is required for lib/*.js syntax checks" >&2
  exit 1
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/appimage-syntax.XXXXXX")"
trap 'rm -rf -- "$TMP_DIR"' EXIT

shopt -s nullglob
js_files=(lib/*.js)
shopt -u nullglob
if [ "${#js_files[@]}" -eq 0 ]; then
  echo "::error::[syntax-check] no lib/*.js files found" >&2
  exit 1
fi

for file in "${js_files[@]}"; do
  base="$(basename -- "$file")"
  # QML library pragmas/imports are not valid JavaScript.
  sed -e '/^[[:space:]]*\.pragma[[:space:]]/d' \
      -e '/^[[:space:]]*\.import[[:space:]]/d' \
      "$file" > "$TMP_DIR/$base"
  node --check "$TMP_DIR/$base"
  echo "OK: node --check $file"
done

if command -v ruff >/dev/null 2>&1; then
  ruff check backend
  echo "OK: ruff check backend"
else
  echo "SKIP: ruff not installed — dev lint not run (install with: python3 -m pip install ruff)"
fi

echo "PASS: syntax-check"
