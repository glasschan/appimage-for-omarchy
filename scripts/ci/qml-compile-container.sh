#!/bin/bash
# qml-compile-container.sh — run qml-compile-check.sh with real Quickshell.
#
# CI/release runners do not ship Quickshell or the Omarchy shell modules.
# This script runs the runtime QML compile gate inside a pinned Arch Linux
# container (Quickshell is in Arch's extra repo) with pinned Omarchy
# Commons/Ui modules, using a headless sway Wayland compositor with the
# pixman software renderer so no display session is required.
#
# qml-compile-check.sh is invoked with QML_COMPILE_REQUIRE=1, so a missing
# engine, missing modules or a headless failure is a hard failure — the gate
# never silently skips in CI.
#
# Requires Docker (present on GitHub-hosted ubuntu runners; arm64 hosts need
# binfmt/qemu for the pinned linux/amd64 image). Bash + Docker only; the QML
# scripts themselves remain dependency-free.
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd -- "$REPO_ROOT"

# Pinned base image: archlinux:base-20261213.0.638843 (digest verified
# against Docker Hub registry) + archived package snapshot of the same date.
# Override with QML_COMPILE_IMAGE / QML_COMPILE_ARCHIVE_DATE.
IMAGE="${QML_COMPILE_IMAGE:-archlinux@sha256:41533ff3bb032b592d715e3b9cb77853bb2135778af096eb618cec6e80eac08c}"
# Pinned Omarchy shell module source (only shell/Commons and shell/Ui are
# fetched; v4.6.1 matches the reviewed shell contract and exists upstream).
# Override with QML_COMPILE_OMARCHY_REPO / QML_COMPILE_OMARCHY_TAG.
OMARCHY_REPO="${QML_COMPILE_OMARCHY_REPO:-https://github.com/omacom/omarchy.git}"
OMARCHY_TAG="${QML_COMPILE_OMARCHY_TAG:-v4.6.1}"
# The pinned official Arch image is linux/amd64 only. Request that platform
# explicitly so this runs on arm64 hosts with binfmt/qemu too; override with
# QML_COMPILE_PLATFORM if the image gains another platform.
PLATFORM="${QML_COMPILE_PLATFORM:-linux/amd64}"
# Pin the Arch package snapshot to the same date as the base image so the
# package layer cannot float as the rolling repos move. Override with
# QML_COMPILE_ARCHIVE_DATE (YYYY/MM/DD).
ARCHIVE_DATE="${QML_COMPILE_ARCHIVE_DATE:-2026/12/13}"

if ! command -v docker >/dev/null 2>&1; then
  echo "::error::[qml-compile-container] docker is required to run the QML compile gate in CI" >&2
  exit 1
fi

docker run --rm \
  --platform "$PLATFORM" \
  -v "$REPO_ROOT:/repo:ro" \
  -w /repo \
  -e OMARCHY_TAG="$OMARCHY_TAG" \
  -e OMARCHY_REPO="$OMARCHY_REPO" \
  -e ARCHIVE_DATE="$ARCHIVE_DATE" \
  -e QML_COMPILE_REQUIRE=1 \
  -e QT_QPA_PLATFORMTHEME= \
  -e QT_STYLE_OVERRIDE= \
  -e QT_QUICK_BACKEND=software \
  "$IMAGE" bash -euo pipefail -c '
    printf "Server = https://archive.archlinux.org/repos/%s/\$repo/os/\$arch\n" \
      "$ARCHIVE_DATE" > /etc/pacman.d/mirrorlist
    # pacman 7 seccomp sandbox is unavailable under qemu/older container
    # seccomp profiles; filesystem sandbox is already disabled in the image.
    sed -i "s/^#DisableSandboxSyscalls/DisableSandboxSyscalls/" /etc/pacman.conf
    pacman -Syu --noconfirm quickshell git sway libcap >/dev/null
    pacman -Q quickshell git sway >&2
    # Arch sway carries cap_sys_nice=ep; the Docker bounding set on
    # GitHub-hosted runners omits CAP_SYS_NICE, making execve fail with
    # EPERM. This is an ephemeral CI container and headless sway needs no
    # capability.
    setcap -r "$(command -v sway)"
    git clone --depth 1 --branch "$OMARCHY_TAG" --filter=blob:none --sparse \
      "$OMARCHY_REPO" /opt/omarchy >/dev/null 2>&1
    git -C /opt/omarchy sparse-checkout set shell/Commons shell/Ui >/dev/null
    export OMARCHY_PATH=/opt/omarchy
    runtime="$(mktemp -d)"
    chmod 700 "$runtime"
    export XDG_RUNTIME_DIR="$runtime" HOME="$runtime"
    # Quickshell needs a Wayland compositor to load PanelWindow; use sway
    # headless wlroots backend with the pixman software renderer.
    export WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 \
           WLR_RENDERER=pixman XDG_SESSION_TYPE=wayland
    sway --unsupported-gpu --config /dev/null >/tmp/sway.log 2>&1 &
    sway_pid=$!
    trap "kill $sway_pid 2>/dev/null || true" EXIT
    for _ in $(seq 1 100); do
      for sock in "$XDG_RUNTIME_DIR"/wayland-*; do
        if [ -S "$sock" ]; then break 2; fi
      done
      sleep 0.2
    done
    wayland_sock=""
    for sock in "$XDG_RUNTIME_DIR"/wayland-*; do
      if [ -S "$sock" ]; then wayland_sock="$sock"; break; fi
    done
    if [ -z "$wayland_sock" ]; then
      echo "::error::[qml-compile-container] headless sway did not create a Wayland socket" >&2
      cat /tmp/sway.log >&2 || true
      exit 1
    fi
    export WAYLAND_DISPLAY="$(basename "$wayland_sock")"
    export QT_QPA_PLATFORM=wayland
    bash scripts/ci/qml-compile-check.sh
  '
