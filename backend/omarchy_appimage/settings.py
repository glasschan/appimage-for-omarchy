# settings.py — user settings stored as plain JSON (Python stdlib only).
#
# Derived from GearLever (c) mijorus, GPL-3.0.
#
# A JSON file at $XDG_CONFIG_HOME/io.github.glasschan.appimage/settings.json.
# Key names mirror the upstream GSettings keys so the semantics stay
# comparable.

import fcntl
import json
import logging
import os
import threading
from contextlib import contextmanager

from . import constants
from .utils import atomic_write

# One exclusive flock per path, reentrant within a thread (nested
# transactions reuse the already-held descriptor) and blocking across
# processes/threads. The lock lives in a stable sibling `.lock` file so an
# atomic replace of the data file cannot change the inode under the lock.
_LOCK_STATE = threading.local()


def _reset_locks_after_fork():
    """A child must re-acquire through its own descriptor: a forked
    process inherits the parent's thread-local bookkeeping and descriptor,
    which would otherwise look like a reentrant hold and silently skip the
    flock."""
    held = getattr(_LOCK_STATE, 'held', None)
    if not held:
        return
    for fd, _depth in list(held.values()):
        try:
            os.close(fd)
        except OSError:
            pass
    held.clear()


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_reset_locks_after_fork)


@contextmanager
def file_lock(path: str):
    """Hold an exclusive, blocking flock for `path` (its `.lock` sibling)."""
    lock_path = path + '.lock'
    held = getattr(_LOCK_STATE, 'held', None)
    if held is None:
        held = _LOCK_STATE.held = {}
    entry = held.get(lock_path)
    if entry is not None:
        fd, depth = entry
        held[lock_path] = (fd, depth + 1)
        try:
            yield
        finally:
            current = held.get(lock_path)
            if current is not None and current[1] > 1:
                held[lock_path] = (current[0], current[1] - 1)
        return

    directory = os.path.dirname(lock_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, 'O_CLOEXEC'):
        flags |= os.O_CLOEXEC
    fd = os.open(lock_path, flags, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        fcntl.flock(fd, fcntl.LOCK_EX)
    except BaseException:
        os.close(fd)
        raise
    held[lock_path] = (fd, 1)
    try:
        yield
    finally:
        held.pop(lock_path, None)
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


_DEFAULTS = {
    'appimages_default_folder': constants.DEFAULT_APPIMAGES_FOLDER,
    'manage_files_outside_default_folder': constants.DEFAULT_MANAGE_OUTSIDE,
    'move_appimage_on_integration': constants.DEFAULT_MOVE_ON_INTEGRATION,
    # Background update checks: first check shortly after login, then
    # every 6 hours by default.
    'update_check_enabled': constants.DEFAULT_UPDATE_CHECK_ENABLED,
    'update_check_interval_minutes': constants.DEFAULT_UPDATE_CHECK_INTERVAL,
    'update_check_delay_minutes': constants.DEFAULT_UPDATE_CHECK_DELAY,
}


def load_settings() -> dict:
    settings = dict(_DEFAULTS)
    path = constants.settings_path()
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            settings.update({k: v for k, v in data.items() if k in _DEFAULTS})
    except FileNotFoundError:
        pass
    except Exception as e:
        logging.warning('Could not read %s: %s', path, e)
    return settings


def save_settings(settings: dict):
    merged = dict(_DEFAULTS)
    merged.update({k: v for k, v in settings.items() if k in _DEFAULTS})
    with file_lock(constants.settings_path()):
        atomic_write(constants.settings_path(),
                     json.dumps(merged, indent=2).encode('utf-8'),
                     mode=0o600)


def get_setting(key: str, default=None):
    value = load_settings().get(key, _DEFAULTS.get(key))
    return default if value is None else value


def appimages_folder() -> str:
    """Absolute path of the managed AppImages folder (default ~/AppImages),
    with `~` expanded like GearLever's _get_appimages_default_destination_path."""
    folder = load_settings()['appimages_default_folder']
    return os.path.abspath(os.path.expanduser(folder))


# ------------------------------------------------------- update-check state
#
# updates-state.json is the plugin's durable record of the last update
# check, one entry per app. An entry PRESENT means a pending release is
# known: it carries the signature that drives the desktop notification
# (available_version + download_size, so only NEWLY available updates
# notify, where upstream notifies on every run), the installability
# verdict, the AppImage path, and the pending release version. Both check
# verbs write it, the listing reports it, and a successful update deletes
# the app's entry. A legacy plain-signature entry still reads as "pending,
# version and verdict unknown".

def updates_state_path() -> str:
    return os.path.join(constants.plugin_config_dir(), 'updates-state.json')


@contextmanager
def updates_state_transaction():
    """Serialize a load/merge/save cycle on updates-state.json.

    Concurrent update jobs and check sweeps each run
    load -> merge -> save; holding this lock across the whole cycle stops
    one writer from overwriting another's entries or resurrecting a verdict
    another just retired."""
    with file_lock(updates_state_path()):
        yield


def load_updates_state() -> dict:
    """The stored per-app record map ({} on any read problem).

    Keys are desktop ids (falling back to the AppImage basename); values
    are the check record — `{signature, installable, path, version}` — or,
    in a file written by an older plugin version, the legacy plain
    signature string."""
    path = updates_state_path()
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        pass
    except Exception as e:
        logging.warning('Could not read %s: %s', path, e)
    return {}


def save_updates_state(state: dict):
    with file_lock(updates_state_path()):
        atomic_write(updates_state_path(),
                     json.dumps(state, indent=2, ensure_ascii=False)
                     .encode('utf-8'),
                     mode=0o600)
