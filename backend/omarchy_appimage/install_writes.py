# install_writes.py — install name resolution + atomic file writes.
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
#
# The security-relevant write primitives (temp-file + fsync + os.replace,
# the O_NOFOLLOW source open) and the one naming rule. provider.py
# re-exports them.

import contextlib
import fcntl
import logging
import os
import shutil
import stat
import tempfile

from .provider_types import InternalError
from .utils import remove_special_chars


_MISSING = object()
_DIR_SENTINEL = object()


def _backup_artifact(path):
    """Snapshot one existing artifact so a failed commit can restore it.

    Returns `_MISSING` when the path did not exist, `_DIR_SENTINEL` for a
    directory (which no write path can replace), otherwise the path of a
    backup file/symlink in the same directory."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return _MISSING
    if stat.S_ISDIR(st.st_mode):
        return _DIR_SENTINEL
    directory = os.path.dirname(path) or '.'
    fd, backup = tempfile.mkstemp(prefix='.gearlever-rollback-',
                                  dir=directory)
    os.close(fd)
    os.unlink(backup)
    try:
        if stat.S_ISLNK(st.st_mode):
            os.symlink(os.readlink(path), backup)
        else:
            try:
                os.link(path, backup, follow_symlinks=False)
            except OSError:
                shutil.copy2(path, backup, follow_symlinks=False)
    except BaseException:
        try:
            os.unlink(backup)
        except OSError:
            pass
        raise
    return backup


def _restore_artifact(path, backup):
    if backup is _DIR_SENTINEL:
        return
    if backup is _MISSING:
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return
        if stat.S_ISDIR(st.st_mode):
            return
        try:
            os.unlink(path)
        except OSError as e:
            logging.warning('rollback: could not remove %s: %s', path, e)
        return
    try:
        os.replace(backup, path)
    except OSError as e:
        logging.warning('rollback: could not restore %s: %s', path, e)


def _discard_backup(backup):
    if backup in (_MISSING, _DIR_SENTINEL):
        return
    try:
        os.unlink(backup)
    except OSError:
        pass


def _resolve_install_names(source_basename: str, desktop_name, version: str,
                           existing_names, taken_desktop_ids=None) -> tuple:
    """Install filename + desktop/icon prefix for a new app, with
    GearLever's conflict suffixing (never overwrite an existing app).

    `desktop_name` (the embedded desktop entry's Name) and `version`
    (X-AppImage-Version) are attacker-controlled embedded fields. Both go
    through remove_special_chars() BEFORE any collision reuse, so every
    candidate reaching os.path.join() is a single flat filename: no
    separator and no '..' component survives, and a colliding package
    cannot write outside the managed directories.

    Non-collision shape is unchanged from upstream: sanitized
    `name.appimage`; collision candidates are `name.appimage_v0_11_3` /
    `name.appimage_N` plus a trailing `.appimage`."""
    appimage_filename = 'gearlever_' + os.path.splitext(source_basename)[0]

    if desktop_name is not None:
        appimage_filename = desktop_name.lower().replace(' ', '_')

    # (GearLever's 'exec-as-name-for-terminal-apps' setting defaults
    # to false, so the extension is always appended here)
    appimage_filename = f'{appimage_filename}.appimage'

    # like upstream, sanitized and lowercased before the collision loop
    app_name_without_ext = remove_special_chars(appimage_filename).lower()
    appimage_filename = app_name_without_ext

    taken_desktop_ids = set(taken_desktop_ids or ())

    def _is_taken(candidate: str) -> bool:
        if candidate in existing_names:
            return True
        return os.path.splitext(candidate)[0] in taken_desktop_ids

    i = 0

    # if there is already an app (or a desktop entry) with the same name,
    # we try not to overwrite / shadow it
    while _is_taken(appimage_filename):
        if i == 0 and version:
            appimage_filename = (app_name_without_ext + '_'
                                 + remove_special_chars(
                                     version.replace('.', '_')))
        else:
            appimage_filename = app_name_without_ext + f'_{i}'

        appimage_filename = appimage_filename + '.appimage'
        i += 1

    return appimage_filename, os.path.splitext(appimage_filename)[0]


def _taken_desktop_ids() -> set:
    """Desktop ids already present in the user applications dir or any
    XDG_DATA_DIRS applications dir (system entries we must not shadow).

    Desktop entries this plugin owns are not collisions: re-integrating or
    repairing an app must reuse its own id instead of suffixing it. Ownership
    is proven by an apps.ini record for the desktop file or by an Exec in
    this plugin's entry-point shape; unowned entries stay taken."""
    from . import constants, launch
    from .desktop_entry import DesktopEntry
    from .ini_config import Config

    owned_ids = set()
    for _section_key, record in Config.iter_app_records():
        desktop_path = record.get('desktop_file_path', '') or ''
        if desktop_path.endswith('.desktop'):
            owned_ids.add(os.path.basename(desktop_path)[:-8])

    dirs = [constants.user_applications_dir()]
    for root in constants.xdg_data_dirs():
        dirs.append(os.path.join(root, 'applications'))
    taken = set()
    for directory in dirs:
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            if not name.endswith('.desktop'):
                continue
            desktop_id = name[:-8]
            if desktop_id in owned_ids:
                continue
            desktop_path = os.path.join(directory, name)
            if not os.path.exists(desktop_path):
                continue
            try:
                entry = DesktopEntry(path=desktop_path)
                if launch.parse_entry_point_exec(entry.getExec()) is not None:
                    continue
            except (OSError, ValueError):
                pass
            taken.add(desktop_id)
    return taken


@contextlib.contextmanager
def _install_lock():
    """Plugin-wide install lock: serializes plan+commit (cross-process)
    so two integrations cannot choose and overwrite the same destination."""
    from . import constants
    lock_dir = constants.plugin_state_dir()
    os.makedirs(lock_dir, mode=0o700, exist_ok=True)
    lock_path = os.path.join(lock_dir, 'install.lock')
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                break
            except InterruptedError:
                continue
        yield lock_path
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


# Public alias for cross-module callers: the preview's destination block
# (cli.py) derives names through this helper, and cli.py must not import a
# provider-internal name.
resolve_install_names = _resolve_install_names


def _replace_destination(dest: str, mode: int, write_body, before_replace=None):
    """Descriptor-safe replace of `dest` with whatever `write_body` writes.

    Shared by `_atomic_install` and `_atomic_write_bytes`: the payload lands
    in a fresh temp file next to `dest` (created exclusively by mkstemp and
    written through its descriptor), is chmod'd + fsync'd, then
    os.replace()'d over the final name. Rename never follows a symlink at
    `dest`, so a planted symlink gets replaced instead of written through,
    and a crash can never leave a truncated file behind.

    `before_replace` is the seam for the running-app grant: called once,
    right before os.replace(), with the complete but not yet visible temp
    file on disk. An exception from it aborts the install and removes the
    temp file."""
    try:
        if stat.S_ISDIR(os.lstat(dest).st_mode):
            raise InternalError(f'refusing to install over a directory: '
                                f'{dest}')
    except FileNotFoundError:
        pass

    dest_dir = os.path.dirname(dest) or '.'
    fd, tmp_path = tempfile.mkstemp(prefix='.gearlever-tmp-', dir=dest_dir)

    try:
        with os.fdopen(fd, 'wb') as out:
            fd = None  # the fdopen context owns it now
            write_body(out)
            os.fchmod(out.fileno(), mode)
            out.flush()
            os.fsync(out.fileno())
        if before_replace is not None:
            before_replace()
        os.replace(tmp_path, dest)
    except BaseException:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _source_identity(stat_result) -> tuple:
    return (stat_result.st_dev, stat_result.st_ino,
            stat_result.st_size, stat_result.st_mtime_ns)


def _atomic_install_verified(src: str, dest: str, mode: int,
                             source_identity=None, before_replace=None):
    """`_atomic_install` plus source-identity verification.

    The plan-time `(dev, ino, size, mtime_ns)` is checked on the SAME
    descriptor that is read into the destination (before and after the
    copy), so a source swapped or modified between plan and commit is
    refused instead of being installed."""
    expected = tuple(source_identity) if source_identity is not None \
        else None

    def _copy_source(out):
        # O_NONBLOCK keeps a planted FIFO from blocking the open — the
        # regular-file check below rejects it right after (regular
        # files ignore the flag)
        src_fd = os.open(os.path.realpath(src),
                         os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            st = os.fstat(src_fd)
            if not stat.S_ISREG(st.st_mode):
                raise InternalError(f'source is not a regular file: {src}')
            if expected is not None and _source_identity(st) != expected:
                raise InternalError(
                    f'source file changed after it was planned: {src}')
            with os.fdopen(src_fd, 'rb') as f:
                src_fd = None  # the fdopen context owns it now
                for chunk in iter(lambda: f.read(1 << 20), b''):
                    out.write(chunk)
                st_after = os.fstat(f.fileno())
            if expected is not None \
                    and _source_identity(st_after) != expected:
                raise InternalError(
                    f'source file changed while it was being copied: {src}')
        finally:
            if src_fd is not None:
                try:
                    os.close(src_fd)
                except OSError:
                    pass

    _replace_destination(dest, mode, _copy_source, before_replace)


def _atomic_install(src: str, dest: str, mode: int, before_replace=None):
    """Descriptor-safe install of `src` at `dest` (signature pinned)."""
    _atomic_install_verified(src, dest, mode, None,
                             before_replace=before_replace)


def _atomic_write_bytes(data: bytes, dest: str, mode: int):
    """Descriptor-safe install of in-memory bytes (the sanitised icon).

    Same temp-file/fsync/replace contract as `_atomic_install`, without a
    source file that could change between planning and commit."""
    _replace_destination(dest, mode, lambda out: out.write(data))


def _user_applications_dir() -> str:
    from . import constants
    return constants.user_applications_dir()
