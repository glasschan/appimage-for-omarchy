# launch_watch.py — discover running AppImages that are not integrated
# yet, and the per-file dismissal record that hides chosen ones.
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
#
# The scan is stateless: it reads /proc once per call and consults the
# integrated apps.ini records plus the dismissed-launches.json record.
# Dismissal is identity-bound: a record stores the file's mtime_ns and
# size, so replacing or updating the AppImage re-arms the prompt.

import json
import logging
import os
import stat

from . import constants, elf
from .ini_config import Config
from .settings import file_lock
from .utils import atomic_write

DISMISSED_FILENAME = 'dismissed-launches.json'
DISMISSED_SCHEMA_VERSION = 1
MAX_DISMISSED = 200


def dismissed_path() -> str:
    return os.path.join(constants.plugin_state_dir(), DISMISSED_FILENAME)


def _ensure_state_dir(path: str):
    """Create the private plugin state directory (0700, best effort)."""
    directory = os.path.dirname(path)
    if not directory:
        return
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        os.chmod(directory, 0o700)
    except OSError:
        pass


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load_dismissed() -> dict:
    """The stored dismissal map, or {} on any missing/corrupt/wrong-shape
    file. Entries without an integer mtime_ns and size are dropped."""
    path = dismissed_path()
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except Exception as e:
        logging.warning('Could not read %s: %s', path, e)
        return {}
    if not isinstance(data, dict):
        return {}
    raw = data.get('dismissed')
    if not isinstance(raw, dict):
        return {}
    entries = {}
    for real, entry in raw.items():
        if not isinstance(real, str) or not real:
            continue
        if not isinstance(entry, dict):
            continue
        mtime_ns = entry.get('mtime_ns')
        size = entry.get('size')
        if not _is_int(mtime_ns) or not _is_int(size):
            continue
        entries[real] = {'mtime_ns': mtime_ns, 'size': size}
    return entries


def save_dismissed(entries: dict):
    """Persist `entries`, pruning records whose file is gone and keeping
    only the most recent MAX_DISMISSED entries (dict insertion order)."""
    path = dismissed_path()
    _ensure_state_dir(path)
    with file_lock(path):
        pruned = {}
        for real, entry in (entries or {}).items():
            if not isinstance(real, str) or not real:
                continue
            if not os.path.isfile(real):
                continue
            if not isinstance(entry, dict):
                continue
            mtime_ns = entry.get('mtime_ns')
            size = entry.get('size')
            if not _is_int(mtime_ns) or not _is_int(size):
                continue
            pruned[real] = {'mtime_ns': mtime_ns, 'size': size}
        if len(pruned) > MAX_DISMISSED:
            pruned = dict(list(pruned.items())[-MAX_DISMISSED:])
        payload = {
            'schema_version': DISMISSED_SCHEMA_VERSION,
            'dismissed': pruned,
        }
        atomic_write(path, json.dumps(
            payload, ensure_ascii=False).encode('utf-8'), mode=0o600)


def dismiss_launch(path: str) -> str:
    """Record the current identity of `path` as dismissed; returns its
    realpath. Raises FileNotFoundError when missing and OSError when the
    path cannot be stated or is not a regular file."""
    real = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    st = os.stat(real)
    if not stat.S_ISREG(st.st_mode):
        raise OSError(f'not a regular file: {real}')
    record_path = dismissed_path()
    _ensure_state_dir(record_path)
    with file_lock(record_path):
        entries = load_dismissed()
        entries.pop(real, None)
        entries[real] = {'mtime_ns': st.st_mtime_ns, 'size': st.st_size}
        save_dismissed(entries)
    return real


def _start_time(proc_root: str, pid: int) -> int:
    """Field 22 (starttime) of /proc/<pid>/stat, or 0 when unreadable.
    The comm field may contain spaces and parentheses, so split after the
    LAST ')'."""
    try:
        with open(os.path.join(proc_root, str(pid), 'stat'),
                  'r', encoding='utf-8', errors='replace') as f:
            data = f.read()
    except OSError:
        return 0
    _head, sep, rest = data.rpartition(')')
    if not sep:
        return 0
    fields = rest.split()
    # fields[0] is field 3 (state), so field 22 is fields[19].
    if len(fields) < 20:
        return 0
    try:
        return int(fields[19])
    except ValueError:
        return 0


def _integrated_paths() -> set:
    """Realpaths of every integrated app recorded in apps.ini. A read
    failure is logged and yields an empty set (the scan still runs)."""
    integrated = set()
    try:
        for _section, record in Config.iter_app_records():
            if not isinstance(record, dict):
                continue
            path = record.get('appimage_path') or record.get('file_path')
            if path:
                integrated.add(os.path.realpath(
                    os.path.abspath(os.path.expanduser(str(path)))))
    except Exception as e:
        logging.warning('Could not read integrated apps: %s', e)
        return set()
    return integrated


def scan_launches(proc_root: str = '/proc') -> list:
    """Scan `proc_root` for running AppImages that are neither integrated
    nor dismissed (with an unchanged identity). Stateless and best-effort:
    a missing/unreadable proc root yields [] and one unreadable process
    never aborts the scan. Returns dicts with keys path, name, pid and
    started, deduplicated by realpath (lowest pid) and sorted by path."""
    try:
        names = os.listdir(proc_root)
    except OSError:
        return []

    integrated = _integrated_paths()
    dismissed = load_dismissed()
    own_pid = os.getpid()
    found = {}

    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == own_pid:
            continue
        try:
            exe = os.readlink(os.path.join(proc_root, name, 'exe'))
        except OSError:
            continue
        if not exe or not os.path.isabs(exe):
            continue
        if exe.endswith(' (deleted)'):
            continue
        real = os.path.realpath(exe)
        try:
            st = os.stat(real)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        try:
            if elf.get_appimage_type(real) == '0':
                continue
        except Exception:
            continue
        if real in integrated:
            continue
        record = dismissed.get(real)
        if (isinstance(record, dict)
                and record.get('mtime_ns') == st.st_mtime_ns
                and record.get('size') == st.st_size):
            continue
        started = _start_time(proc_root, pid)
        existing = found.get(real)
        if existing is None or pid < existing['pid']:
            found[real] = {
                'path': real,
                'name': os.path.basename(real),
                'pid': pid,
                'started': started,
            }

    return sorted(found.values(), key=lambda item: item['path'])
