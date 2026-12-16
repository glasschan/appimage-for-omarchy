#!/bin/bash
# qml-compile-container.sh — run qml-compile-check.sh with real Quickshell.
#
# CI/release runners do not ship Quickshell or the Omarchy shell modules.
# This script runs the runtime QML compile gate inside a pinned Arch Linux
# container (Quickshell is in Arch's extra repo) with pinned Omarchy
# Commons/Ui modules, using Quickshell's offscreen Qt platform so no
# compositor or display session is required.
#
# qml-compile-check.sh is invoked with QML_COMPILE_REQUIRE=1, so a missing
# engine, missing modules or a headless failure is a hard failure — the gate
# never silently skips in CI.
#
# Requires Docker (present on GitHub-hosted ubuntu runners). Bash + Docker
# only; the QML scripts themselves remain dependency-free.
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd -- "$REPO_ROOT"

# Pinned base image: archlinux:base-20261213.0.638843 (digest verified
# against Docker Hub registry). Override with QML_COMPILE_IMAGE.
IMAGE="${QML_COMPILE_IMAGE:-archlinux@sha256:41533ff3bb032b592d715e3b9cb77853bb2135778af096eb618cec6e80eac08c}"
# Pinned Omarchy shell module source (only shell/Commons and shell/Ui are
# fetched; v4.6.1 matches the reviewed shell contract and exists upstream).
# Override with QML_COMPILE_OMARCHY_REPO / QML_COMPILE_OMARCHY_TAG.
OMARCHY_REPO="${QML_COMPILE_OMARCHY_REPO:-https://github.com/omacom/omarchy.git}"
OMARCHY_TAG="${QML_COMPILE_OMARCHY_TAG:-v4.6.1}"

if ! command -v docker >/dev/null 2>&1; then
  echo "::error::[qml-compile-container] docker is required to run the QML compile gate in CI" >&2
  exit 1
fi

docker run --rm \
  -v "$REPO_ROOT:/repo:ro" \
  -w /repo \
  -e OMARCHY_TAG="$OMARCHY_TAG" \
  -e OMARCHY_REPO="$OMARCHY_REPO" \
  -e QML_COMPILE_REQUIRE=1 \
  -e QT_QPA_PLATFORM=offscreen \
  -e QT_QPA_PLATFORMTHEME= \
  -e QT_STYLE_OVERRIDE= \
  -e QT_QUICK_BACKEND=software \
  "$IMAGE" bash -euo pipefail -c '
    pacman -Syu --noconfirm quickshell git >/dev/null
    git clone --depth 1 --branch "$OMARCHY_TAG" --filter=blob:none --sparse \
      "$OMARCHY_REPO" /opt/omarchy >/dev/null 2>&1
    git -C /opt/omarchy sparse-checkout set shell/Commons shell/Ui >/dev/null
    export OMARCHY_PATH=/opt/omarchy
    runtime="$(mktemp -d)"
    chmod 700 "$runtime"
    export XDG_RUNTIME_DIR="$runtime" HOME="$runtime"
    bash scripts/ci/qml-compile-check.sh
  '
