# AppImage for Omarchy

![AppImage for Omarchy — panel preview](preview.png)

[![CI](https://github.com/glasschan/appimage-for-omarchy/actions/workflows/ci.yml/badge.svg)](https://github.com/glasschan/appimage-for-omarchy/actions/workflows/ci.yml)

An [Omarchy](https://omarchy.org) plugin that keeps all your AppImages behind
one bar button. Add an AppImage and it shows up in your app menu with an icon.
From the same panel you can launch it, update it, or remove it.

There is no daemon: the panel is plain QML, and the Python backend runs only
when it is needed — when you press something, or when it checks for updates
in the background.

## Install

```sh
omarchy plugin add https://github.com/glasschan/appimage-for-omarchy --enable
```

Later on:

```sh
omarchy plugin update io.github.glasschan.appimage
omarchy restart shell   # after an update
omarchy plugin remove io.github.glasschan.appimage
```

## Using it

Click the bar button to open the panel. The header is a row of icon buttons
with tooltips: **Integrate**, **Refresh**, **Check updates**, **Update all**,
**Pin**, and **Settings**.

### Add an AppImage

Any of these gets you to the same place:

- drag a file onto the bar icon or onto the panel
- paste a path, or a release URL (GitHub, GitLab, Codeberg, Forgejo, or a
  plain download link)
- pick one from `~/Downloads`, or press **Browse…**

You always get a preview first: the app's name and version, where it will be
installed, and how the download will be checked. **Confirm** installs it,
**Esc** backs out. Nothing is downloaded or installed before that.

If you open an AppImage outside the plugin, it offers to integrate it: a
desktop notification and an accent dot on the bar, then an **Integrate** /
**Not now** card when the panel is opened (Integrate goes through the same
preview first; Not now remembers that file until it is replaced). Detection
is event-driven from Hyprland window events plus a scan on panel open — no
polling and no daemon.

### Launch, update, remove

- **Launch** starts the app from its row. A row shows a dot while the app is
  running.
- **Update** replaces an app with the newest release. If the app is running,
  you're asked before it gets closed. Downloads keep going if you close the
  panel, and an interrupted one can be retried.
- **Remove** (press twice) sends the AppImage, its menu entry and its icon to
  the trash — and touches nothing else. If the trash took them, an **Undo**
  button puts them back.

Updates are checked on a schedule and announced with a desktop notification;
the bar badge counts what's waiting. **Update all** does the lot after one
confirmation.

### Update sources

When you add an app from a URL, the plugin works out where its updates come
from. You can change that per app in the panel — for example to follow a
different release file, or to point an app you added from a local file at its
releases page.

### Pin and settings

**Pin** keeps the panel open as a small floating window instead of a
full-screen overlay (this session only — it doesn't persist). **Settings**
controls whether and how often updates are checked.

## Requirements

- **python3 3.11+.** The backend uses only the standard library, so there is
  nothing to `pip install`. If python3 is missing, the panel says so and
  offers an **Install Python** button that opens a terminal running
  `omarchy pkg add python` — nothing happens until you press it.
- **fuse2** (`libfuse.so.2`), to *run* type-2 AppImages. Some systems don't
  ship it. Adding, listing, updating and removing don't need it, and if a
  launch fails while it's missing, the error names it as the likely cause.
- `notify-send` for the update notifications. Without it everything still
  works, you just don't get the pop-up.

The AppImage is never run to read its name, version or icon.

## How it stays safe

- Downloads are https-only, go to public addresses only, and have size and
  time limits.
- An update is installed only if it matches a checksum published by the
  source. If the source publishes none, the app is marked **cannot verify**
  and no update is offered for it.
- The one exception: adding an app straight from a URL with no checksum. The
  file must at least look like an AppImage and be the size the server
  promised — and the preview tells you so before you confirm.
- Installs are all-or-nothing, and removing an app only touches files that
  belong to it.

The full rules are in [backend/CONTRACT.md](backend/CONTRACT.md).

## Good to know

- AppImages that use DwarFS can be updated once they're added, but a new one
  can't be added: its details can't be read without running it.
- Settings and per-app update sources live in
  `~/.config/io.github.glasschan.appimage/` (`settings.json`, `apps.ini`).

## Development

Load it straight from a checkout:

```sh
omarchy plugin validate "$PWD"
omarchy plugin enable io.github.glasschan.appimage
omarchy restart shell
```

Checks:

```sh
bash scripts/ci/security-gates.sh      # backend rules (also runs in CI)
bash scripts/ci/qml-property-gate.sh   # every property we assign is declared
bash scripts/ci/qml-compile-check.sh   # every QML entry point compiles
```

The last two catch a nasty one: assigning a property a QML type doesn't
declare is a compile error, so the whole panel fails to load — and the shell
swallows the error, leaving you with a bar button that does nothing.
The compile check needs Quickshell; without it, it skips.

The panel talks to `backend/main.py` over a JSON contract; every command
and its output is documented in [backend/CONTRACT.md](backend/CONTRACT.md).

## Releases

The version lives in `manifest.json`, and that is the only place to bump
it. Push a tag `v<version>` and the release workflow checks it against the
manifest, runs the tests, and publishes a zip on the
[Releases](https://github.com/glasschan/appimage-for-omarchy/releases) page.
The history is in [CHANGELOG.md](CHANGELOG.md).

## License

GPL-3.0. The backend is derived from
[GearLever](https://github.com/mijorus/gearlever) (GPL-3.0, mijorus), and the
icons are from [tabler-icons](https://github.com/tabler/tabler-icons)
(MIT, Paweł Kuna). See [LICENSE](LICENSE) and [NOTICE](NOTICE).
