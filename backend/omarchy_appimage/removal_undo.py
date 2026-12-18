# removal_undo.py — single-step undo for the last removed app.
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
#
# --remove records the artifacts it moved to the FreeDesktop Trash plus
# the app's apps.ini sections in a 0600 manifest under
# $XDG_STATE_HOME/io.github.glasschan.appimage/last-removal.json. Undo
# verifies the requested target against that manifest and restores every
# file and config section, rolling restored files back to the Trash if a
# later step fails.

import json
import logging
import os
import stat
from types import SimpleNamespace

from . import constants, trash
from .ini_config import Config
from .utils import atomic_write


MANIFEST_FILENAME = 'last-removal.json'
MANIFEST_SCHEMA_VERSION = 1


class UndoRemoveError(Exception):
    """The last removal cannot be undone as requested."""


def manifest_path() -> str:
    return os.path.join(constants.plugin_state_dir(), MANIFEST_FILENAME)


def _is_within(path: str, container: str) -> bool:
    return path == container or path.startswith(container + os.sep)


def _valid_abs(path) -> bool:
    return (isinstance(path, str) and bool(path) and '\x00' not in path
            and os.path.isabs(path))


def _valid_original_path(path) -> bool:
    if not _valid_abs(path):
        return False
    normalized = os.path.abspath(path)
    trash_abs = os.path.abspath(trash.trash_root())
    return not _is_within(normalized, trash_abs)


def _valid_trashed_path(path) -> bool:
    if not _valid_abs(path):
        return False
    normalized = os.path.abspath(path)
    files_dir = os.path.abspath(os.path.join(trash.trash_root(), 'files'))
    return (os.path.dirname(normalized) == files_dir
            and os.path.basename(normalized) not in ('', '.', '..'))


def _valid_desktop_id(value) -> bool:
    if not isinstance(value, str):
        return False
    if not value:
        return True
    if value in ('.', '..') or '/' in value or '\\' in value:
        return False
    return os.path.basename(value) == value


def _normalize_removed(removed):
    if not isinstance(removed, (list, tuple)) or not removed:
        return None
    out = []
    seen = set()
    for path in removed:
        if not _valid_original_path(path) or path in seen:
            return None
        seen.add(path)
        out.append(path)
    return out


def _normalize_trashed(trashed, removed_set: set):
    if not isinstance(trashed, (list, tuple)) or not trashed:
        return None
    out = []
    seen = set()
    for entry in trashed:
        if not isinstance(entry, dict):
            return None
        original = entry.get('original')
        trashed_path = entry.get('trashed')
        if original not in removed_set or original in seen:
            return None
        if not _valid_original_path(original):
            return None
        if not _valid_trashed_path(trashed_path):
            return None
        seen.add(original)
        out.append({'original': original, 'trashed': trashed_path})
    if seen != removed_set:
        return None
    return out


def _normalize_config(config):
    if config is None:
        return {}
    if not isinstance(config, dict):
        return None
    out = {}
    for key in ('app', 'update_manager'):
        if key not in config:
            continue
        section = config[key]
        if not isinstance(section, dict):
            return None
        clean = {}
        for name, value in section.items():
            if not isinstance(name, str) or not isinstance(value, str):
                return None
            clean[name] = value
        out[key] = clean
    return out


def _validate_manifest(data):
    if not isinstance(data, dict):
        return None
    if data.get('schema_version') != MANIFEST_SCHEMA_VERSION:
        return None
    desktop_id = data.get('desktop_id', '')
    if not _valid_desktop_id(desktop_id):
        return None
    file_path = data.get('file_path', '')
    if not _valid_original_path(file_path):
        return None
    desktop_file_path = data.get('desktop_file_path', '')
    if desktop_file_path is None:
        desktop_file_path = ''
    if not isinstance(desktop_file_path, str):
        return None
    if desktop_file_path and not _valid_original_path(desktop_file_path):
        return None
    name = data.get('name', '')
    if name is None:
        name = ''
    if not isinstance(name, str):
        return None
    removed = _normalize_removed(data.get('removed'))
    if removed is None:
        return None
    trashed = _normalize_trashed(data.get('trashed'), set(removed))
    if trashed is None:
        return None
    config = _normalize_config(data.get('config', {}))
    if config is None:
        return None
    return {
        'schema_version': MANIFEST_SCHEMA_VERSION,
        'desktop_id': desktop_id,
        'desktop_file_path': desktop_file_path,
        'file_path': file_path,
        'name': name,
        'removed': removed,
        'trashed': trashed,
        'config': config,
    }


def save_manifest(record: dict):
    """Atomically write `record` as the 0600 removal manifest."""
    path = manifest_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    payload = json.dumps(record, indent=2, ensure_ascii=False).encode('utf-8')
    atomic_write(path, payload, mode=0o600)
    return path


def load_manifest():
    """Return the validated manifest, or None when missing/corrupt."""
    path = manifest_path()
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        logging.warning('Could not read removal manifest %s: %s', path, e)
        return None
    record = _validate_manifest(data)
    if record is None:
        logging.warning('Ignoring invalid removal manifest %s', path)
    return record


def clear_manifest():
    path = manifest_path()
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        logging.warning('Could not clear removal manifest %s: %s', path, e)


def save_removal(desktop_id: str, file_path: str, removed, trashed,
                 config_snapshot=None, name: str = '',
                 desktop_file_path: str = ''):
    """Save the last removal only when every removed path was trashed.

    Any partial/delete removal clears a stale earlier manifest instead, so
    undo can never restore a removal that was not fully recoverable.
    Returns the validated manifest record, or None when not restorable."""
    removed_n = _normalize_removed(removed)
    trashed_n = (_normalize_trashed(trashed, set(removed_n))
                 if removed_n is not None else None)
    config_n = _normalize_config(config_snapshot)
    if removed_n is None or trashed_n is None or config_n is None:
        clear_manifest()
        return None
    record = {
        'schema_version': MANIFEST_SCHEMA_VERSION,
        'desktop_id': desktop_id if isinstance(desktop_id, str) else '',
        'desktop_file_path': (desktop_file_path
                              if isinstance(desktop_file_path, str) else ''),
        'file_path': file_path if isinstance(file_path, str) else '',
        'name': name if isinstance(name, str) else '',
        'removed': removed_n,
        'trashed': trashed_n,
        'config': config_n,
    }
    record = _validate_manifest(record)
    if record is None:
        clear_manifest()
        return None
    try:
        save_manifest(record)
    except OSError as e:
        logging.warning('Could not save removal manifest: %s', e)
        clear_manifest()
        return None
    return record


def _matches_target(target: str, record: dict) -> bool:
    if not isinstance(target, str):
        return False
    target = target.strip()
    if not target:
        return False
    if target == record.get('file_path'):
        return True
    desktop_id = record.get('desktop_id') or ''
    if desktop_id:
        if target == desktop_id:
            return True
        if desktop_id.endswith('.desktop') and target == desktop_id[:-8]:
            return True
    return False


def _rollback_restored(restored_entries: list):
    for entry in reversed(restored_entries):
        original = entry['original']
        trashed_path = entry['trashed']
        try:
            if not os.path.lexists(original):
                continue
            if os.path.lexists(trashed_path):
                logging.warning(
                    'Cannot roll back %s: trash destination exists',
                    original)
                continue
            trash._move_no_clobber(original, trashed_path)
        except Exception as e:
            logging.warning('Could not roll back %s to Trash: %s',
                            original, e)


def restore_last_removal(target: str):
    """Restore the manifest's files and config if `target` matches it.

    Returns a dict with the manifest record and restored_paths. Raises
    UndoRemoveError on a missing/invalid manifest, a non-matching target,
    a stale trashed entry, an existing destination, or a failed restore
    (after best-effort rollback of any files already moved during this
    call)."""
    record = load_manifest()
    if record is None:
        raise UndoRemoveError('No removable app found to restore')
    if not _matches_target(target, record):
        raise UndoRemoveError(
            f'{target!r} does not match the last removed app')

    entries = record['trashed']
    # Validate EVERY entry before moving anything, so a stale trash file or
    # an existing destination cannot leave a half-restored app behind.
    for entry in entries:
        try:
            trash._validate_restore(entry['trashed'], entry['original'])
        except FileExistsError:
            raise UndoRemoveError(
                f'Destination already exists: {entry["original"]}')
        except FileNotFoundError:
            raise UndoRemoveError(
                f'Removed file is no longer available: '
                f'{entry["original"]}')
        except (OSError, ValueError) as e:
            raise UndoRemoveError(str(e))

    restored = []
    try:
        for entry in entries:
            original = trash.restore_from_trash(
                entry['trashed'], entry['original'])
            restored.append({
                'original': original,
                'trashed': entry['trashed'],
            })
        Config.restore_app_config(
            SimpleNamespace(file_path=record['file_path']),
            record.get('config') or {})
    except Exception as e:
        _rollback_restored(restored)
        raise UndoRemoveError(f'Could not restore removed app: {e}')

    clear_manifest()
    return {
        'record': record,
        'restored_paths': [entry['original'] for entry in restored],
    }
