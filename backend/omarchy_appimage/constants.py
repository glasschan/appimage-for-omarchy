# constants.py — application constants.
#
# Derived from GearLever (c) mijorus, GPL-3.0.
# Managed-folder and desktop-file defaults mirror GearLever's GSettings
# schema (data/it.mijorus.gearlever.gschema.xml).

import json
import os

APP_ID = 'io.github.glasschan.appimage'
APP_NAME = 'AppImage for Omarchy'

# Mirror of GearLever's `appimages-default-folder` GSettings default.
DEFAULT_APPIMAGES_FOLDER = '~/AppImages'

# Mirror of GearLever's `manage-files-outside-default-folder` default.
DEFAULT_MANAGE_OUTSIDE = True

# Mirror of GearLever's `move-appimage-on-integration` default.
DEFAULT_MOVE_ON_INTEGRATION = True

# Background update checks: enabled, first check 5 minutes after the
# service starts, then every 6 hours.
DEFAULT_UPDATE_CHECK_ENABLED = True
DEFAULT_UPDATE_CHECK_INTERVAL = 360
DEFAULT_UPDATE_CHECK_DELAY = 5

# update-check scheduling bounds enforced by --set-setting: 15 minutes is
# the floor, the fastest sensible manual-refresh cadence.
MIN_UPDATE_CHECK_INTERVAL = 15


def _manifest_version() -> str:
    """The plugin version from the repository's manifest.json — the single
    source of truth (README/CONTRACT release bumps touch only that file).
    A missing or unreadable manifest must never stop the backend from
    importing, so the fallback is a neutral semver string."""
    manifest = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))),
        'manifest.json')
    try:
        with open(manifest, encoding='utf-8') as f:
            version = json.load(f).get('version')
        if isinstance(version, str) and version.strip():
            return version.strip()
    except (OSError, ValueError, AttributeError):
        pass
    return '0.0.0'


BACKEND_VERSION = _manifest_version()

JSON_SCHEMA_VERSION = 1


def backend_dir() -> str:
    """The absolute path of the running plugin's backend directory (the
    one holding main.py), derived from this module's __file__, never from
    a recorded value. Desktop entries launched through the scale-aware
    entry point are re-pointed here whenever the recorded directory stops
    matching."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def home_dir() -> str:
    return os.path.expanduser('~')


def xdg_data_home() -> str:
    """Respect $XDG_DATA_HOME (default ~/.local/share).

    GearLever hard-codes ~/.local/share; honouring XDG_DATA_HOME is a
    deliberate deviation so tests and sandboxes can isolate the backend."""
    value = os.environ.get('XDG_DATA_HOME')
    if value:
        return os.path.abspath(os.path.expanduser(value))
    return os.path.join(home_dir(), '.local', 'share')


def xdg_config_home() -> str:
    """Respect $XDG_CONFIG_HOME (default ~/.config)."""
    value = os.environ.get('XDG_CONFIG_HOME')
    if value:
        return os.path.abspath(os.path.expanduser(value))
    return os.path.join(home_dir(), '.config')


def xdg_data_dirs() -> list:
    """Respect $XDG_DATA_DIRS (default /usr/local/share:/usr/share),
    returning the non-empty directory roots in search order."""
    value = os.environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share'
    return [root for root in value.split(':') if root]


def xdg_state_home() -> str:
    """Respect $XDG_STATE_HOME (default ~/.local/state). Hosts the
    plugin's volatile state (background job documents and their logs)."""
    value = os.environ.get('XDG_STATE_HOME')
    if value:
        return os.path.abspath(os.path.expanduser(value))
    return os.path.join(home_dir(), '.local', 'state')


def process_environment() -> dict:
    """The caller's process environment (`os.environ`), the launch
    handover's base map: the image is exec'd with the caller's variables
    plus GDK_SCALE only when the compositor query proved a different
    focused-monitor factor. This is a hand-over, never a trust boundary.
    Tests patch this seam."""
    return os.environ


def user_applications_dir() -> str:
    return os.path.join(xdg_data_home(), 'applications')


def plugin_config_dir() -> str:
    return os.path.join(xdg_config_home(), APP_ID)


def plugin_state_dir() -> str:
    return os.path.join(xdg_state_home(), APP_ID)


def settings_path() -> str:
    return os.path.join(plugin_config_dir(), 'settings.json')


def app_config_path() -> str:
    return os.path.join(plugin_config_dir(), 'apps.ini')
