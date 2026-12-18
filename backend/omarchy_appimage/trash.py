# trash.py — FreeDesktop Trash implementation (Python stdlib only).
#
# Derived from GearLever (c) mijorus, GPL-3.0.
#
# A self-contained implementation of the FreeDesktop Trash Specification
# 1.0 using $XDG_DATA_HOME/Trash.

import errno
import logging
import os
import shutil
import stat
import tempfile
import urllib.parse
from datetime import datetime

from . import constants


def trash_root() -> str:
    return os.path.join(constants.xdg_data_home(), 'Trash')


def _ensure_layout():
    for sub in ('files', 'info'):
        os.makedirs(os.path.join(trash_root(), sub), exist_ok=True)


def _remove_destination(dest_path: str, is_dir: bool):
    try:
        if is_dir:
            shutil.rmtree(dest_path)
        else:
            os.unlink(dest_path)
    except OSError:
        pass


def _reserve_destination(files_dir: str, info_dir: str, name: str,
                         is_dir: bool):
    """Exclusively claim `name`, `name.2`, ... in files/ and info/.

    The files/ entry is the reservation (a placeholder file, or an empty
    directory for a directory move), created O_EXCL|O_NOFOLLOW; the
    matching .trashinfo is also claimed exclusively so a stale info-only
    record is never overwritten. Returns (dest_path, info_path)."""
    candidate = name
    i = 2
    while True:
        dest = os.path.join(files_dir, candidate)
        info_path = os.path.join(info_dir, candidate + '.trashinfo')
        try:
            if is_dir:
                os.mkdir(dest, 0o700)
            else:
                fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                             | os.O_NOFOLLOW, 0o600)
                os.close(fd)
        except FileExistsError:
            pass
        else:
            try:
                info_fd = os.open(
                    info_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    | os.O_NOFOLLOW, 0o600)
            except FileExistsError:
                _remove_destination(dest, is_dir)
            except BaseException:
                _remove_destination(dest, is_dir)
                raise
            else:
                os.close(info_fd)
                return dest, info_path
        candidate = f'{name}.{i}'
        i += 1


def _write_trashinfo(info: str, info_path: str, info_dir: str):
    """Write `info` to an unpredictable temp file in Trash/info through
    its 0600 fd, then atomically replace the reserved .trashinfo path."""
    fd, tmp_info = tempfile.mkstemp(
        dir=info_dir, prefix='.trashinfo-', suffix='.tmp')
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(info)
        fd = -1
        os.replace(tmp_info, info_path)
        tmp_info = None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_info is not None:
            try:
                os.unlink(tmp_info)
            except OSError:
                pass


def _move_to_destination(path: str, dest_path: str, is_dir: bool):
    if not is_dir:
        # same-fs rename replaces the placeholder file; cross-fs falls
        # back to copy+unlink inside shutil.move
        shutil.move(path, dest_path)
        return
    try:
        # same-fs rename replaces the empty placeholder directory
        os.rename(path, dest_path)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        # cross-fs: copy into the reserved directory, then drop the source
        shutil.copytree(path, dest_path, symlinks=True,
                        dirs_exist_ok=True)
        shutil.rmtree(path)


def send_to_trash(path: str) -> str:
    """Move `path` into the user trash dir; returns the path inside
    Trash/files. Raises OSError on failure (the caller decides whether to
    fall back to deletion)."""
    path = os.path.abspath(path)
    if not os.path.lexists(path):
        raise FileNotFoundError(path)

    _ensure_layout()
    root = trash_root()
    files_dir = os.path.join(root, 'files')
    info_dir = os.path.join(root, 'info')
    basename = os.path.basename(path.rstrip('/'))
    is_dir = os.path.isdir(path) and not os.path.islink(path)
    dest_path, info_path = _reserve_destination(
        files_dir, info_dir, basename, is_dir)

    # .trashinfo first: per spec, an info file without its file is
    # recoverable, a trashed file without info is not.
    deletion_date = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
    quoted_path = urllib.parse.quote(path, safe='/')
    info = (f'[Trash Info]\n'
            f'Path={quoted_path}\n'
            f'DeletionDate={deletion_date}\n')

    try:
        _write_trashinfo(info, info_path, info_dir)
        _move_to_destination(path, dest_path, is_dir)
    except BaseException:
        try:
            os.unlink(info_path)
        except OSError:
            pass
        if os.path.lexists(path):
            _remove_destination(dest_path, is_dir)
        raise

    logging.debug('Trashed %s -> %s', path, dest_path)
    return dest_path


_HARDLINK_FALLBACK_ERRNOS = {
    errno.EXDEV,
    errno.EPERM,
    errno.EOPNOTSUPP,
    getattr(errno, 'ENOTSUP', errno.EOPNOTSUPP),
    errno.ENOSYS,
    errno.EMLINK,
    errno.EINVAL,
}


def _link_then_unlink(src: str, dst: str):
    os.link(src, dst, follow_symlinks=False)
    try:
        os.unlink(src)
    except BaseException:
        try:
            os.unlink(dst)
        except OSError:
            pass
        raise


def _copy_then_claim(src: str, dst: str, src_st):
    parent = os.path.dirname(dst)
    fd, tmp_path = tempfile.mkstemp(
        dir=parent, prefix='.restore-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as out, open(src, 'rb') as inp:
            fd = -1
            shutil.copyfileobj(inp, out)
            out.flush()
            os.fsync(out.fileno())
        shutil.copystat(src, tmp_path, follow_symlinks=False)
        os.chmod(tmp_path, stat.S_IMODE(src_st.st_mode))
        try:
            reserve_fd = os.open(
                dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600)
        except FileExistsError:
            raise FileExistsError(dst)
        os.close(reserve_fd)
        replaced = False
        try:
            os.replace(tmp_path, dst)
            tmp_path = None
            replaced = True
        except BaseException:
            if not replaced:
                try:
                    os.unlink(dst)
                except OSError:
                    pass
            raise
        try:
            os.unlink(src)
        except BaseException:
            try:
                os.unlink(dst)
            except OSError:
                pass
            raise
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _move_no_clobber(src: str, dst: str):
    """Move `src` to `dst` without ever replacing an existing `dst`.

    Same-filesystem moves use a no-follow hardlink + unlink (the link
    itself is the exclusive claim, so a concurrent file at `dst` raises
    FileExistsError). Symlinks and cross-device moves fall back to native
    symlink/copy paths that also claim the destination exclusively and
    remove any partially created destination when the source unlink
    fails."""
    if os.path.lexists(dst):
        raise FileExistsError(dst)
    src_st = os.lstat(src)
    if stat.S_ISLNK(src_st.st_mode):
        try:
            _link_then_unlink(src, dst)
            return
        except FileExistsError:
            raise
        except OSError as e:
            if e.errno not in _HARDLINK_FALLBACK_ERRNOS:
                raise
        target = os.readlink(src)
        try:
            os.symlink(target, dst)
        except FileExistsError:
            raise FileExistsError(dst)
        try:
            os.unlink(src)
        except BaseException:
            try:
                os.unlink(dst)
            except OSError:
                pass
            raise
        return
    try:
        _link_then_unlink(src, dst)
        return
    except FileExistsError:
        raise
    except OSError as e:
        if e.errno not in _HARDLINK_FALLBACK_ERRNOS:
            raise
    _copy_then_claim(src, dst, src_st)


def _is_within(path: str, container: str) -> bool:
    return path == container or path.startswith(container + os.sep)


def _validate_restore(trashed_path: str, original_path: str):
    if not isinstance(trashed_path, str) or not isinstance(original_path, str):
        raise ValueError('trash paths must be strings')
    if not trashed_path or '\x00' in trashed_path:
        raise ValueError('invalid trashed path')
    if not original_path or '\x00' in original_path:
        raise ValueError('invalid original path')
    if not os.path.isabs(original_path):
        raise ValueError('original path must be absolute')

    trashed_abs = os.path.abspath(trashed_path)
    files_dir = os.path.abspath(os.path.join(trash_root(), 'files'))
    if (os.path.dirname(trashed_abs) != files_dir
            or os.path.basename(trashed_abs) in ('', '.', '..')):
        raise ValueError('trashed path is not a direct child of Trash/files')
    if os.path.realpath(os.path.dirname(trashed_abs)) \
            != os.path.realpath(files_dir):
        raise ValueError('trashed path is not a direct child of Trash/files')

    st = os.lstat(trashed_abs)
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
        raise ValueError('only regular files and symlinks can be restored')

    original_abs = os.path.abspath(original_path)
    trash_abs = os.path.abspath(trash_root())
    trash_real = os.path.realpath(trash_abs)
    if _is_within(original_abs, trash_abs) \
            or _is_within(os.path.realpath(original_abs), trash_real):
        raise ValueError('original path must be outside the Trash')

    parent = os.path.dirname(original_abs)
    if not os.path.exists(parent):
        raise FileNotFoundError(parent)
    if not os.path.isdir(parent):
        raise NotADirectoryError(parent)
    if os.path.lexists(original_abs):
        raise FileExistsError(original_abs)
    return trashed_abs, original_abs


def restore_from_trash(trashed_path: str, original_path: str) -> str:
    """Move a direct child of Trash/files back to `original_path`.

    The inverse of `send_to_trash`, with the safety checks that implies:
    only a direct child of Trash/files is accepted, only a regular file or
    symlink is restored, the original must be absolute and outside the
    Trash, the destination must not exist and its parent must already
    exist. The destination is claimed without clobbering, and the matching
    .trashinfo is removed only after the move succeeds."""
    trashed_abs, original_abs = _validate_restore(
        trashed_path, original_path)
    _move_no_clobber(trashed_abs, original_abs)

    info_path = os.path.join(
        trash_root(), 'info', os.path.basename(trashed_abs) + '.trashinfo')
    try:
        os.unlink(info_path)
    except FileNotFoundError:
        pass
    except OSError as e:
        logging.warning('Could not remove trash info %s: %s', info_path, e)

    logging.debug('Restored %s -> %s', trashed_abs, original_abs)
    return original_abs
