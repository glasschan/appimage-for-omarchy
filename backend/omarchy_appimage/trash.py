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
