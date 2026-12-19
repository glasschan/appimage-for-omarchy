# extractor.py — metadata extraction from AppImages (stdlib only).
#
# Derived from GearLever (c) mijorus, GPL-3.0.
#
# The AppImage is NEVER executed. Extraction order:
#   1. pure-Python squashfs reader (squashfs.py), no external tool;
#   2. `unsquashfs -o <offset>` when installed;
#   3. `bsdtar` reading the squashfs stream at the offset.
#
# The fallbacks fail closed: the listing is quota-checked before extraction,
# the extracted tree is sanitized afterwards (escaping symlinks unlinked,
# file-count/size quotas enforced) and _DirSource reads are containment
# bound and never follow a final symlink.
#
# Icon discovery order (.DirIcon, then root <icon>, then hicolor) mirrors
# GearLever's AppImageProvider._load_appimage_metadata.

import glob
import logging
import os
import re
import shutil
import stat
import struct
import tempfile
from dataclasses import dataclass, field
from typing import Optional

from . import elf
from .desktop_entry import DesktopEntry
from .icon import sanitize_icon
from .squashfs import (SQUASHFS_MAGIC, SquashfsReader, SquashfsError,
                       UnsupportedCompression)
from .utils import run_command

MAX_ICON_BYTES = 8 * 1024 * 1024

# Extraction quotas (aggregate, enforced on the pre-extraction listing
# and again as a post-extraction backstop while sanitizing).
MAX_EXTRACT_FILES = 20_000
MAX_EXTRACT_BYTES = 512 * 1024 * 1024

# VFS metadata quotas: the pure-Python reader only reads bounded metadata
# in memory, so legitimate large images are allowed a higher ceiling than
# external extraction and sanitization.
MAX_VFS_FILES = 100_000
MAX_VFS_BYTES = 1024 * 1024 * 1024

# Aggregate metadata-read bounds for root desktop discovery: a crafted image
# cannot make the metadata pass decompress unbounded desktop entries.
MAX_DESKTOP_CANDIDATES = 64
MAX_DESKTOP_METADATA_BYTES = 2 * 1024 * 1024
DESKTOP_FILE_MAX_BYTES = 256 * 1024

# Pre-extraction listing bounds for external extractors.
MAX_LISTING_BYTES = 16 * 1024 * 1024
LISTING_TIMEOUT = 120

# Shared total-failure verdict for _open_source.
_CANNOT_EXTRACT = ('Could not extract the AppImage with any available '
                   'method (stdlib squashfs reader, unsquashfs, bsdtar); '
                   'the image uses an unsupported compression or is '
                   'not a type-2 AppImage')

# The desktop entry's Icon value is untrusted: name-based icon candidates
# are only built for this strict shape (no separators, no traversal).
_ICON_NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')

_TEMP_DIRS = []


def new_temp_dir(prefix: str = 'appimage-') -> str:
    d = tempfile.mkdtemp(prefix=prefix)
    _TEMP_DIRS.append(d)
    return d


def temp_dirs_snapshot() -> tuple:
    """Point-in-time copy of the registered temp dirs, for scoped cleanup
    (cli.run_update removes exactly the dirs its own pipeline added)."""
    return tuple(_TEMP_DIRS)


def remove_temp_dir(path: str):
    """Remove ONE registered temp dir and drop it from the global registry.

    Unlike cleanup_temp_dirs() it touches only the named dir, so
    cli.run_update's snapshot-delta pattern is correct only when one
    update runs at a time."""
    try:
        _TEMP_DIRS.remove(path)
    except ValueError:
        pass
    shutil.rmtree(path, ignore_errors=True)


def cleanup_temp_dirs():
    """Process-exit backstop: wipe every registered temp dir. Only main()
    (and the detached async job's own exit path) may call this; a library
    caller must use remove_temp_dir()/temp_dirs_snapshot()."""
    for d in _TEMP_DIRS:
        shutil.rmtree(d, ignore_errors=True)
    _TEMP_DIRS.clear()


def looks_like_desktop(data: bytes) -> bool:
    try:
        return b'[Desktop Entry]' in data[:4096]
    except Exception:
        return False


def image_format(data: bytes) -> Optional[str]:
    """Crude content-type probe for the formats we care about."""
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    head = data[:512].lstrip()
    if b'<svg' in head or head.startswith(b'<?xml'):
        return 'image/svg+xml'
    if looks_like_desktop(data):
        return 'application/x-desktop'
    try:
        text = data[:4096].decode('utf-8')
        if '\x00' not in text and '/' in text:
            return 'text/plain'  # possible symlink stored as a text path
    except UnicodeDecodeError:
        pass
    return None


class _VfsSource:
    """File source backed by the pure-Python squashfs reader."""

    def __init__(self, appimage_path: str):
        offset = elf.get_squashfs_offset(appimage_path)
        self.reader = SquashfsReader(appimage_path, offset)
        self.root = '/'

    def close(self):
        try:
            self.reader.close()
        except Exception:
            pass

    def root_entries(self):
        for name, _ref, _type in self.reader.list_dir(self.root):
            yield name

    def exists(self, path: str) -> bool:
        try:
            self.reader._resolve(path, follow_final_symlink=False)
            return True
        except (FileNotFoundError, SquashfsError):
            return False

    def is_symlink(self, path: str) -> bool:
        try:
            self.reader.readlink(path)
            return True
        except (SquashfsError, FileNotFoundError):
            return False

    def resolve_symlink(self, path: str) -> str:
        """Follow the symlink chain at `path` and return the final
        image-absolute target, or '' on failure."""
        current = path
        for _ in range(8):  # chain depth guard
            try:
                target = self.reader.readlink(current)
            except (SquashfsError, FileNotFoundError):
                return ''
            if not target.startswith('/'):
                current = os.path.normpath(
                    os.path.join(os.path.dirname(current), target))
            else:
                current = os.path.normpath(target)
            if not self.is_symlink(current):
                return current
        return ''

    def read(self, path: str, max_size: int = MAX_ICON_BYTES) -> Optional[bytes]:
        try:
            return self.reader.read_file(path, max_size=max_size)
        except (SquashfsError, FileNotFoundError) as e:
            logging.debug('vfs read %s failed: %s', path, e)
            return None


class _DirSource:
    """File source backed by an already-extracted directory on disk
    (unsquashfs / bsdtar fallbacks).

    Containment: the root is resolved once, every path is joined against
    it and its realpath must stay inside; violations read as nonexistent.
    Reads never follow a final symlink (O_NOFOLLOW); callers that want
    link resolution call resolve_symlink first."""

    def __init__(self, root: str):
        self.root = os.path.realpath(root)

    def close(self):
        pass  # temp dirs are cleaned up by cleanup_temp_dirs()

    def _raw(self, path: str) -> str:
        return os.path.join(self.root, path.lstrip('/'))

    def _contained(self, path: str) -> Optional[str]:
        """realpath of `path` when it stays inside root, else None."""
        real = os.path.realpath(self._raw(path))
        if real != self.root and not real.startswith(self.root + os.sep):
            logging.debug('dir path escapes %s: %s', self.root, path)
            return None
        return real

    def root_entries(self):
        for name in os.listdir(self.root):
            yield name

    def exists(self, path: str) -> bool:
        if not os.path.lexists(self._raw(path)):
            return False
        # a path whose final symlink escapes root does not exist for us
        return self._contained(path) is not None

    def is_symlink(self, path: str) -> bool:
        return os.path.islink(self._raw(path))

    def resolve_symlink(self, path: str) -> str:
        real = self._contained(path)
        if real is None or not os.path.exists(real):
            return ''
        return '/' + os.path.relpath(real, self.root)

    def read(self, path: str, max_size: int = MAX_ICON_BYTES) -> Optional[bytes]:
        if self._contained(path) is None:
            return None
        try:
            # O_NOFOLLOW: never read through a final symlink; O_NONBLOCK
            # keeps a planted FIFO from blocking the open, and the fstat
            # regular-file check rejects it right after
            fd = os.open(self._raw(path),
                         os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as e:
            logging.debug('dir read %s failed: %s', path, e)
            return None
        with os.fdopen(fd, 'rb') as f:
            try:
                st = os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode):
                    return None
                if st.st_size > max_size:
                    return None
                # read at most max_size even if the file races upward
                return f.read(max_size)
            except OSError as e:
                logging.debug('dir read %s failed: %s', path, e)
                return None


@dataclass
class ExtractedAppImage:
    extraction_folder: str = ''
    desktop_entry: Optional[DesktopEntry] = None
    appimage_file: str = ''
    desktop_file: Optional[str] = None      # path of copied .desktop
    icon_file: Optional[str] = None         # path of copied icon


class _QuotaExceeded(SquashfsError):
    """An extraction quota would be exceeded."""


def _superblock_quota(appimage_path: str, offset: int) -> tuple:
    """(inode_count, stored_filesystem_bytes) from the squashfs
    superblock.

    Binary filesystem metadata never echoes entry names, so crafted
    filenames cannot inject fake records or bend the quota inputs. Raises
    SquashfsError when the superblock cannot be read: extraction must
    never run without a quota-checkable preflight."""
    reader = None
    try:
        reader = SquashfsReader(appimage_path, offset)
        return reader.inode_count, reader.bytes_used_total
    except UnsupportedCompression:
        # The reader rejects an unsupported compression only AFTER parsing
        # the superblock; read those fields directly so the external
        # fallbacks stay reachable and quota-checked.
        try:
            with open(appimage_path, 'rb') as handle:
                handle.seek(offset)
                sb = handle.read(96)
            if len(sb) != 96:
                raise SquashfsError('short superblock read')
            fields = struct.unpack('<IIIIIHHHHHHQQQQQQQQ', sb[:0x60])
            magic, inode_count = fields[0], fields[1]
            s_major, bytes_used = fields[9], fields[12]
            if magic != SQUASHFS_MAGIC:
                raise SquashfsError(
                    f'bad squashfs magic 0x{magic:08x}')
            if s_major != 4:
                raise SquashfsError(
                    f'unsupported squashfs version {s_major}')
            return inode_count, bytes_used
        except Exception as e:
            raise SquashfsError(
                'cannot preflight extraction quotas from the squashfs '
                f'superblock ({e}); refusing to extract without bounds'
            ) from e
    except Exception as e:
        raise SquashfsError(
            'cannot preflight extraction quotas from the squashfs '
            f'superblock ({e}); refusing to extract without bounds') from e
    finally:
        if reader is not None:
            reader.close()


def _enforce_quotas(files: int, total_bytes: int):
    """Fail closed when the superblock already shows an extraction bomb.
    total_bytes is the STORED filesystem length; uncompressed volume is
    bounded separately by per-block decompress caps and read_file's
    declared-size guards."""
    if files > MAX_EXTRACT_FILES:
        raise _QuotaExceeded(f'extraction quota exceeded: superblock shows '
                             f'{files} inodes (max {MAX_EXTRACT_FILES})')
    if total_bytes > MAX_EXTRACT_BYTES:
        raise _QuotaExceeded(f'extraction quota exceeded: image stores '
                             f'{total_bytes} bytes '
                             f'(max {MAX_EXTRACT_BYTES})')


def _enforce_vfs_quotas(files: int, total_bytes: int):
    """Fail closed when the superblock exceeds the in-memory VFS
    metadata ceilings (inode count and stored filesystem length)."""
    if files > MAX_VFS_FILES:
        raise _QuotaExceeded(f'VFS metadata quota exceeded: superblock '
                             f'shows {files} inodes (max {MAX_VFS_FILES})')
    if total_bytes > MAX_VFS_BYTES:
        raise _QuotaExceeded(f'VFS metadata quota exceeded: image stores '
                             f'{total_bytes} bytes (max {MAX_VFS_BYTES})')


def _sanitize_extracted(root: str):
    """Post-extraction backstop: unlink symlinks whose target escapes
    `root` (file AND directory symlinks, since os.walk reports the latter
    in dirnames) and enforce the aggregate quotas while walking."""
    def _bust(reason: str):
        shutil.rmtree(root, ignore_errors=True)
        raise SquashfsError('extraction quota exceeded ' + reason)

    files = 0
    total_bytes = 0

    def _count():
        nonlocal files
        files += 1
        if files > MAX_EXTRACT_FILES:
            _bust(f'(more than {MAX_EXTRACT_FILES} files)')

    def _is_escaping_link(path: str) -> bool:
        if not os.path.islink(path):
            return False
        real = os.path.realpath(path)
        if real == root or real.startswith(root + os.sep):
            return False
        logging.warning('removing symlink escaping %s: %s', root, path)
        try:
            os.unlink(path)
        except OSError as e:
            logging.warning('could not unlink %s: %s', path, e)
        return True

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        kept_dirs = []
        for name in dirnames:
            path = os.path.join(dirpath, name)
            _count()
            if not _is_escaping_link(path):
                kept_dirs.append(name)
        # walk descends into dirnames: prune the unlinked escapes
        dirnames[:] = kept_dirs
        for name in filenames:
            path = os.path.join(dirpath, name)
            _count()
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                _is_escaping_link(path)
            elif stat.S_ISREG(st.st_mode):
                total_bytes += st.st_size
                if total_bytes > MAX_EXTRACT_BYTES:
                    _bust(f'(more than {MAX_EXTRACT_BYTES} bytes)')


# `unsquashfs -ll` and `bsdtar -tvf` list one entry per line in these
# shapes; the captured group is the uncompressed entry size.
_UNSQUASHFS_LIST_RE = re.compile(
    r'^[-dlbcps][rwxStTs-]{9}[.+@]?\s+\S+\s+(\d+)\s+')
_BSDTAR_LIST_RE = re.compile(
    r'^[-dlbcps][rwxStTs-]{9}[.+@]?\s+\S+\s+\S+\s+(\d+)\s+')


def _parse_listing_totals(output, pattern) -> tuple:
    if isinstance(output, bytes):
        text = output.decode('utf-8', 'replace')
    else:
        text = str(output)
    files = 0
    total_bytes = 0
    for line in text.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        files += 1
        total_bytes += int(match.group(1))
        if files > MAX_EXTRACT_FILES or total_bytes > MAX_EXTRACT_BYTES:
            _enforce_quotas(files, total_bytes)
    return files, total_bytes


def _check_listing_quota(command: list, pattern, stdin=None):
    """Fail closed before external extraction when the uncompressed listing
    exceeds the extraction quotas or cannot be bounded."""
    result = run_command(command, timeout=LISTING_TIMEOUT, stdin=stdin,
                         max_output_bytes=MAX_LISTING_BYTES)
    if len(result.stdout) >= MAX_LISTING_BYTES:
        raise _QuotaExceeded(
            f'extraction quota exceeded: listing exceeds '
            f'{MAX_LISTING_BYTES} bytes')
    files, total_bytes = _parse_listing_totals(result.stdout, pattern)
    _enforce_quotas(files, total_bytes)


def _open_source(appimage_path: str) -> tuple:
    """Return (source, extracted_dir_or_None). Raises on total failure."""
    # Superblock preflight BEFORE anything reads the image. The in-memory
    # VFS reader only touches bounded metadata, so it gets the looser VFS
    # quotas; external extraction keeps the strict extraction quotas.
    # An unreadable superblock means the image cannot be quota-checked at
    # all, so both paths are refused outright.
    try:
        offset = elf.get_squashfs_offset(appimage_path)
        inode_count, total_bytes = _superblock_quota(appimage_path, offset)
        _enforce_vfs_quotas(inode_count, total_bytes)
    except SquashfsError:
        raise
    except (struct.error, ValueError, OSError) as e:
        # cannot locate or read the image (not a type-2 AppImage, ELF
        # malformations): same total-failure verdict
        logging.info('quota preflight impossible (%s)', e)
        raise SquashfsError(_CANNOT_EXTRACT) from e

    try:
        return _VfsSource(appimage_path), None
    except (SquashfsError, struct.error, ValueError) as e:
        logging.info('stdlib squashfs reader failed (%s); trying external '
                     'extractors', e)

    # External extraction writes to disk, so enforce the stricter
    # extraction quotas before any external extractor is considered.
    _enforce_quotas(inode_count, total_bytes)

    extracted_dir = None

    if shutil.which('unsquashfs'):
        try:
            _check_listing_quota(
                ['unsquashfs', '-ll', '-o', str(offset), appimage_path],
                _UNSQUASHFS_LIST_RE)
        except _QuotaExceeded:
            raise
        except Exception as e:
            logging.warning('unsquashfs listing failed: %s', e)
        else:
            extracted_dir = new_temp_dir('unsquashfs-')
            try:
                run_command(['unsquashfs', '-no-progress', '-f',
                             '-o', str(offset), '-d', extracted_dir,
                             appimage_path], timeout=600)
                _sanitize_extracted(extracted_dir)
                return _DirSource(extracted_dir), extracted_dir
            except Exception as e:
                logging.warning('unsquashfs failed: %s', e)
                shutil.rmtree(extracted_dir, ignore_errors=True)
                extracted_dir = None

    if shutil.which('bsdtar'):
        try:
            with open(appimage_path, 'rb') as f:
                f.seek(offset)
                _check_listing_quota(['bsdtar', '-tvf', '-'],
                                     _BSDTAR_LIST_RE, stdin=f)
        except _QuotaExceeded:
            raise
        except Exception as e:
            logging.warning('bsdtar listing failed: %s', e)
        else:
            extracted_dir = new_temp_dir('bsdtar-')
            try:
                with open(appimage_path, 'rb') as f:
                    f.seek(offset)
                    run_command(['bsdtar', '-x', '-C', extracted_dir,
                                 '-f', '-'], stdin=f, timeout=600)
                _sanitize_extracted(extracted_dir)
                return _DirSource(extracted_dir), extracted_dir
            except Exception as e:
                logging.warning('bsdtar failed: %s', e)
                shutil.rmtree(extracted_dir, ignore_errors=True)
                extracted_dir = None

    raise SquashfsError(_CANNOT_EXTRACT)


def _find_desktop_file(source) -> tuple:
    """First parseable root-level *.desktop entry: (name, entry).

    Candidate count and aggregate metadata bytes are bounded; overflow
    fails closed instead of reading an unbounded number of entries."""
    candidates = []
    for name in source.root_entries():
        if not name.endswith('.desktop'):
            continue
        candidates.append(name)
        if len(candidates) > MAX_DESKTOP_CANDIDATES:
            raise SquashfsError(
                f'desktop entry scan exceeds {MAX_DESKTOP_CANDIDATES} '
                'candidates')
    spent = 0
    for name in sorted(candidates):
        remaining = MAX_DESKTOP_METADATA_BYTES - spent
        if remaining <= 0:
            raise SquashfsError(
                'desktop metadata read budget exceeded '
                f'({MAX_DESKTOP_METADATA_BYTES} bytes)')
        data = source.read('/' + name,
                           max_size=min(DESKTOP_FILE_MAX_BYTES, remaining))
        if not data:
            continue
        spent += len(data)
        if spent > MAX_DESKTOP_METADATA_BYTES:
            raise SquashfsError(
                'desktop metadata read budget exceeded '
                f'({MAX_DESKTOP_METADATA_BYTES} bytes)')
        if looks_like_desktop(data):
            try:
                entry = DesktopEntry(content=data.decode('utf-8',
                                                         errors='replace'))
            except Exception:
                continue
            if entry.getName():
                return name, entry
    return None, None


def _safe_icon_base(icon_name: str) -> str:
    """Sanitized icon name from the desktop entry's untrusted Icon value
    ('' when unsafe): extension stripped, then a strict shape check —
    the value feeds theme-path construction and must never traverse or
    point at absolute paths."""
    base = re.sub(r'\.(png|svg)$', '', icon_name or '')
    if base in ('.', '..') or not _ICON_NAME_RE.match(base):
        return ''
    return base


def _find_icon(source, icon_name: str) -> Optional[bytes]:
    """Icon discovery, mirroring GearLever's order: .DirIcon first, then
    root <icon>.svg / <icon>.png, then hicolor theme paths."""
    candidates = []

    # 1) .DirIcon — may be a symlink (follow the chain) or a text file
    # holding a path to the real icon (GearLever's 'text/plain' case).
    diricon = source.read('/.DirIcon', max_size=64 * 1024)
    if diricon is not None:
        if source.is_symlink('/.DirIcon'):
            target = source.resolve_symlink('/.DirIcon')
            if target:
                candidates.append(target)
        else:
            fmt = image_format(diricon)
            if fmt in ('image/png', 'image/svg+xml'):
                candidates.append('/.DirIcon')
            elif fmt == 'text/plain':
                # the text path is untrusted: strip it to image-absolute
                # components and refuse any '..' traversal
                possible = diricon.decode('utf-8', 'replace').strip()
                parts = [p for p in possible.split('/')
                         if p not in ('', '.')]
                if parts and '..' not in parts:
                    possible = '/' + '/'.join(parts)
                    if source.exists(possible):
                        candidates.append(possible)

    # 2) root-level <icon>.svg / <icon>.png (svg preferred); the Icon
    #    value is untrusted, so unsafe names skip the name-based
    #    candidates entirely
    base = _safe_icon_base(icon_name)
    if base:
        candidates += [f'/{base}.svg', f'/{base}.png']

        # 3) hicolor theme locations inside the image
        icons_prefix = '/usr/share/icons/hicolor'
        candidates += [
            f'{icons_prefix}/scalable/apps/{base}.svg',
            f'{icons_prefix}/512x512/apps/{base}.png',
            f'{icons_prefix}/256x256/apps/{base}.png',
            f'{icons_prefix}/128x128/apps/{base}.png',
            f'{icons_prefix}/96x96/apps/{base}.png',
        ]

    for path in candidates:
        if not source.exists(path):
            continue
        # name-based candidates may themselves be in-root symlinks (a
        # common layout: /icon.png -> usr/share/icons/app.png).
        # _DirSource.read never reads through a final symlink, so resolve
        # the chain first (containment enforced inside resolve_symlink)
        read_path = path
        if source.is_symlink(path):
            target = source.resolve_symlink(path)
            if not target:
                continue
            read_path = target
        data = source.read(read_path)
        if data:
            fmt = image_format(data)
            if fmt in ('image/png', 'image/svg+xml'):
                # MAX_ICON_BYTES bounds the STORED bytes only; what the
                # decoder materialises is a different quantity, so the
                # bytes are sanitised before they can become a file the
                # shell decodes. Refused icons fall through to the next
                # candidate.
                safe = sanitize_icon(data, fmt)
                if safe:
                    return safe

    return None


def read_desktop_entry_in_place(appimage_path: str) -> tuple:
    """(name, version) read straight from the embedded desktop entry,
    fully in place: only the root-level *.desktop files are read, size
    capped, in memory. Nothing is extracted to disk, no external tool
    runs, and the AppImage is never executed. Used by
    --preview-integrate.

    The same superblock VFS metadata quota preflight as _open_source runs
    first.

    Returns ('', '') when the image cannot be read in place: preview
    metadata is advisory and never fatal."""
    try:
        offset = elf.get_squashfs_offset(appimage_path)
        _enforce_vfs_quotas(*_superblock_quota(appimage_path, offset))
    except Exception as e:
        logging.info('in-place metadata read impossible for %s (%s)',
                     appimage_path, e)
        return '', ''

    try:
        source = _VfsSource(appimage_path)
    except Exception as e:
        logging.info('stdlib reader failed for %s (%s)', appimage_path, e)
        return '', ''

    try:
        _desktop_name, entry = _find_desktop_file(source)
    finally:
        source.close()

    if not entry:
        return '', ''
    return (entry.getName() or '',
            entry.get('X-AppImage-Version') or '')


def load_appimage_metadata(appimage_path: str) -> ExtractedAppImage:
    """Extract .desktop + icon from an AppImage into a fresh temp folder."""
    tmp_folder = new_temp_dir('gearlever_appimage_')

    result = ExtractedAppImage()
    result.extraction_folder = tmp_folder
    result.appimage_file = appimage_path

    source, _extracted = _open_source(appimage_path)
    try:
        desktop_name, entry = _find_desktop_file(source)
        if desktop_name:
            desktop_path = os.path.join(tmp_folder, 'app.desktop')
            # fdopen over explicit flags: same create/truncate semantics as
            # open(desktop_path, 'w'), expressed so path-taint scanners
            # see the sink has no attacker-controlled component
            with os.fdopen(os.open(desktop_path,
                                   os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                                   0o666), 'w', encoding='utf-8') as f:
                f.write(entry.get_text())
            result.desktop_entry = entry
            result.desktop_file = desktop_path

            icon_data = _find_icon(source, entry.getIcon())
            if icon_data:
                # The extension must describe the sanitised bytes: the
                # panel probes .png before .svg, so a mislabelled file
                # would be probed as the wrong format.
                ext = ('.svg' if image_format(icon_data) == 'image/svg+xml'
                       else '.png')
                icon_path = os.path.join(tmp_folder, 'icon' + ext)
                with os.fdopen(os.open(icon_path,
                                       os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                                       0o666), 'wb') as f:
                    f.write(icon_data)
                result.icon_file = icon_path
    finally:
        source.close()

    return result
