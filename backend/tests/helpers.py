# helpers.py — shared test utilities (not a test module itself).
#
# Derived from GearLever (c) mijorus, GPL-3.0. Test suite written for
# this plugin; integration behaviour verified against GearLever upstream.

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_PY = os.path.join(BACKEND_DIR, 'main.py')

if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

FIXTURES_DIR = '/tmp/appimage-testfiles'
# Versioned name: a stale real download at the old `nvim.appimage` path
# must never satisfy the hermetic tests.
NVIM_FIXTURE = os.path.join(FIXTURES_DIR, 'nvim-hermetic-v1.appimage')


def download_fixture() -> str:
    """Return the deterministic, offline Neovim-shaped type-2 AppImage
    fixture, materializing it on first use (None on filesystem failure).

    The fixture is generated in-process from stdlib primitives by
    `_hermetic_appimage_bytes()`; nothing here performs network I/O. The
    historical function name is kept so every existing consumer works
    unchanged.
    """
    try:
        if not os.path.exists(NVIM_FIXTURE) \
                or os.path.getsize(NVIM_FIXTURE) != \
                len(_hermetic_appimage_bytes()):
            write_fixture(NVIM_FIXTURE)
    except OSError:
        return None
    return NVIM_FIXTURE


class FakeXDGTestCase(unittest.TestCase):
    """Base class: every test runs against an isolated HOME/XDG sandbox.

    Tests must never touch the real user home.
    """

    def setUp(self):
        self.sandbox = tempfile.mkdtemp(prefix='omarchy-appimage-test-')
        self.data_home = os.path.join(self.sandbox, 'data')
        self.config_home = os.path.join(self.sandbox, 'config')
        self.state_home = os.path.join(self.sandbox, 'state')
        self.cache_home = os.path.join(self.sandbox, 'cache')
        self.runtime_dir = os.path.join(self.sandbox, 'runtime')
        self.home = os.path.join(self.sandbox, 'home')
        for d in (self.data_home, self.config_home, self.state_home,
                  self.cache_home, self.runtime_dir, self.home):
            os.makedirs(d, exist_ok=True)
        os.chmod(self.runtime_dir, 0o700)

        self._isolated_env = {
            'HOME': self.home,
            'XDG_DATA_HOME': self.data_home,
            'XDG_CONFIG_HOME': self.config_home,
            'XDG_STATE_HOME': self.state_home,
            'XDG_CACHE_HOME': self.cache_home,
            'XDG_RUNTIME_DIR': self.runtime_dir,
        }
        self._old_env = {k: os.environ.get(k)
                         for k in self._isolated_env}
        os.environ.update(self._isolated_env)

        self.addCleanup(self._restore)
        self.addCleanup(shutil.rmtree, self.sandbox, ignore_errors=True)

    def _restore(self):
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    # ------------------------------------------------------------ sandbox

    @property
    def managed_dir(self) -> str:
        return os.path.join(self.home, 'AppImages')

    @property
    def applications_dir(self) -> str:
        return os.path.join(self.data_home, 'applications')

    @property
    def plugin_jobs_dir(self) -> str:
        """The plugin's job-document directory inside the sandbox
        ($XDG_STATE_HOME/io.github.glasschan.appimage/jobs)."""
        return os.path.join(self.state_home,
                            'io.github.glasschan.appimage', 'jobs')

    @property
    def trash_files(self) -> str:
        return os.path.join(self.data_home, 'Trash', 'files')

    @property
    def trash_info(self) -> str:
        return os.path.join(self.data_home, 'Trash', 'info')

    def put_fake_appimage(self, name: str, content: bytes = None) -> str:
        """A minimal file that passes AppImage magic detection (type 2):
        ELF magic + \\x41\\x49\\x02 at bytes 8..10. Enough for list/remove
        flows that never need to extract anything."""
        path = os.path.join(self.sandbox, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_bytes(content if content is not None
                               else b'\x7fELF\x02\x01\x01' + b'\x00' + b'\x41\x49\x02')
        return path

    def install_fake_app(self, desktop_name='fakeapp',
                         app_name='Fake App') -> tuple:
        """Simulate an already-integrated app: managed AppImage + .desktop
        + icon, exactly the layout install_file produces. Enough for
        list/remove/update-source flows that never need to extract."""
        os.makedirs(os.path.join(self.managed_dir, '.icons'), exist_ok=True)
        os.makedirs(self.applications_dir, exist_ok=True)

        appimage = os.path.join(self.managed_dir,
                                desktop_name + '.appimage')
        Path(appimage).write_bytes(b'\x7fELF\x02\x01\x01\x00\x41\x49\x02padding')
        os.chmod(appimage, 0o755)

        icon = os.path.join(self.managed_dir, '.icons', desktop_name + '.png')
        Path(icon).write_bytes(b'\x89PNG\r\n\x1a\n')

        desktop = os.path.join(self.applications_dir,
                               desktop_name + '.desktop')
        Path(desktop).write_text(f'''[Desktop Entry]
Name={app_name}
Exec=env DESKTOPINTEGRATION=1 {appimage}
TryExec={appimage}
Icon={icon}
Type=Application
Terminal=false
X-AppImage-Version=1.0
''')
        return appimage, desktop, icon

    # ---------------------------------------------------------- subprocess

    def cli_env(self, extra_env: dict = None) -> dict:
        """The environment a child CLI runs with: the full XDG sandbox
        (including XDG_STATE_HOME, where the plugin keeps its state) plus
        any caller overrides."""
        env = dict(os.environ)
        env.update(self._isolated_env)
        if extra_env:
            env.update(extra_env)
        return env

    def run_cli(self, *args, check=False, extra_env: dict = None
                ) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, MAIN_PY, *args],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=self.cli_env(extra_env), timeout=300, check=check)


def make_minimal_elf(is64: bool = True, big_endian: bool = False,
                     e_shoff: int = 0x1000, e_shentsize: int = 64,
                     e_shnum: int = 3, e_machine: int = 0x3E) -> bytes:
    """Hand-built ELF header for offset/arch unit tests (no fixture
    needed)."""
    endian = '>' if big_endian else '<'
    header = bytearray(64)

    header[0:4] = b'\x7fELF'
    header[4] = 2 if is64 else 1
    header[5] = 2 if big_endian else 1
    struct.pack_into(endian + 'H', header, 0x12, e_machine)

    if is64:
        struct.pack_into(endian + 'Q', header, 0x28, e_shoff)
        struct.pack_into(endian + 'HH', header, 0x3A, e_shentsize, e_shnum)
    else:
        struct.pack_into(endian + 'I', header, 0x20, e_shoff)
        struct.pack_into(endian + 'HH', header, 0x2E, e_shentsize, e_shnum)

    # AppImage type-2 magic at bytes 8..10
    header[8:11] = b'\x41\x49\x02'
    return bytes(header)


def make_elf_with_sections(sections: dict, is64: bool = True,
                           big_endian: bool = False,
                           e_machine: int = 0x3E) -> bytes:
    """Hand-built ELF with a real section table for the section-reading
    code paths (elf._read_sections / read_upd_info).

    `sections` maps section name -> raw content bytes; a .shstrtab is
    generated automatically. Layout: ELF header | section data | .shstrtab
    | section header table (with the leading NULL entry)."""
    endian = '>' if big_endian else '<'
    ehsize = 64 if is64 else 52
    shentsize = 64 if is64 else 40

    # section-name string table ('\0' + name + '\0' for each section)
    strtab = bytearray(b'\x00')
    name_offsets = {}
    for name in list(sections) + ['.shstrtab']:
        name_offsets[name] = len(strtab)
        strtab += name.encode('ascii') + b'\x00'
    strtab = bytes(strtab)

    offset = ehsize
    entries = []                       # (sh_name, sh_offset, sh_size)
    for name, blob in sections.items():
        entries.append((name_offsets[name], offset, len(blob)))
        offset += len(blob)
    strtab_offset = offset
    offset += len(strtab)
    shoff = offset

    # section 0 is the NULL entry, the last one is .shstrtab
    shnum = len(sections) + 2
    shstrndx = len(sections) + 1

    header = bytearray(ehsize)
    header[0:4] = b'\x7fELF'
    header[4] = 2 if is64 else 1
    header[5] = 2 if big_endian else 1
    header[6] = 1                      # EI_VERSION
    header[8:11] = b'\x41\x49\x02'     # AppImage type-2 magic
    struct.pack_into(endian + 'H', header, 0x12, e_machine)

    if is64:
        struct.pack_into(endian + 'Q', header, 0x28, shoff)
        struct.pack_into(endian + 'HHH', header, 0x3A,
                         shentsize, shnum, shstrndx)
    else:
        struct.pack_into(endian + 'I', header, 0x20, shoff)
        struct.pack_into(endian + 'HHH', header, 0x2E,
                         shentsize, shnum, shstrndx)

    def shdr(name_off: int, data_off: int, size: int) -> bytes:
        # sh_name, sh_type=PROGBITS, sh_flags, sh_addr, sh_offset, sh_size,
        # sh_link, sh_info, sh_addralign, sh_entsize
        if is64:
            return struct.pack(endian + 'IIQQQQIIQQ',
                               name_off, 1, 0, 0, data_off, size, 0, 0, 1, 0)
        return struct.pack(endian + 'IIIIIIIIII',
                           name_off, 1, 0, 0, data_off, size, 0, 0, 1, 0)

    table = bytearray(shentsize)       # NULL section
    for name_off, data_off, size in entries:
        table += shdr(name_off, data_off, size)
    table += shdr(name_offsets['.shstrtab'], strtab_offset, len(strtab))

    blob = bytes(header)
    for name, content in sections.items():
        blob += content
    blob += strtab + bytes(table)
    return blob


# ----------------------------------------------------- hermetic AppImage
# A small, deterministic type-2 AppImage built with stdlib only. It embeds
# the Neovim-shaped desktop entry/icon/appdata the integration tests rely
# on, so the whole suite runs offline in seconds.

NVIM_UPD_INFO = ('gh-releases-zsync|neovim|neovim|latest|'
                 'nvim-linux-x86_64.appimage.zsync')
NVIM_DESKTOP = (b'[Desktop Entry]\n'
                b'Type=Application\n'
                b'Name=Neovim\n'
                b'Exec=nvim %F\n'
                b'Icon=nvim\n'
                b'X-AppImage-Version=v0.11.3\n')
# > 2 blocks at block_size 4096: exercises the multi-block read path without
# shipping a 10 MB real binary.
NVIM_BINARY = (b'#!/bin/sh\n'
               b'# synthetic multi-block payload for the hermetic fixture\n'
               + b'# padding\n' * 900)

_SQUASHFS_MAGIC = 0x73717368
_SQUASHFS_INVALID_FRAG = 0xFFFFFFFF
_SQUASHFS_BLOCK_SIZE = 4096


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    body = kind + payload
    return (struct.pack('>I', len(payload)) + body
            + struct.pack('>I', zlib.crc32(body) & 0xffffffff))


def make_png(width: int = 8, height: int = 8) -> bytes:
    """A valid minimal RGBA PNG (IHDR/IDAT/IEND only) for icon tests."""
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    raw = bytearray()
    for _ in range(height):
        raw.append(0)                      # filter type 0
        raw.extend(b'\x00\x00\x00\xff' * width)
    return (b'\x89PNG\r\n\x1a\n'
            + _png_chunk(b'IHDR', ihdr)
            + _png_chunk(b'IDAT', zlib.compress(bytes(raw), 9))
            + _png_chunk(b'IEND', b''))


NVIM_PNG = make_png()


def _sqfs_meta_block(data: bytes) -> bytes:
    """One SquashFS metadata block (compressed when worthwhile)."""
    compressed = zlib.compress(data, 9)
    if len(compressed) < len(data) and len(compressed) < 0x8000:
        return struct.pack('<H', len(compressed)) + compressed
    if len(data) >= 0x8000:
        raise ValueError('metadata block exceeds the 8 KiB squashfs limit')
    return struct.pack('<H', 0x8000 | len(data)) + data


def _build_hermetic_squashfs() -> bytes:
    """Build a valid SquashFS 4.0 (gzip) image from a tiny fixed tree.

    Supports directories, regular files with multiple blocks, and
    symlinks; metadata fits one inode block and one directory block so
    the reader's offsets are easy to derive exactly."""
    block_size = _SQUASHFS_BLOCK_SIZE
    nodes = {}

    def ensure_dir(path: str):
        existing = nodes.get(path)
        if existing is not None:
            return existing
        if path == '/':
            node = {'kind': 'dir', 'path': '/', 'name': '',
                    'parent': None, 'children': []}
            nodes['/'] = node
            return node
        parent_path, name = os.path.split(path)
        parent = ensure_dir(parent_path or '/')
        node = {'kind': 'dir', 'path': path, 'name': name,
                'parent': parent, 'children': []}
        nodes[path] = node
        parent['children'].append(node)
        return node

    ensure_dir('/')
    files = {
        '/nvim.desktop': NVIM_DESKTOP,
        '/AppRun': b'#!/bin/sh\nexit 0\n',
        '/usr/bin/nvim': NVIM_BINARY,
        '/usr/share/icons/hicolor/128x128/apps/nvim.png': NVIM_PNG,
    }
    symlinks = {
        '/.DirIcon': 'nvim.png',
        '/nvim.png': 'usr/share/icons/hicolor/128x128/apps/nvim.png',
    }
    for path, data in files.items():
        parent_path, name = os.path.split(path)
        parent = ensure_dir(parent_path or '/')
        node = {'kind': 'file', 'path': path, 'name': name,
                'parent': parent, 'children': [], 'data': data}
        nodes[path] = node
        parent['children'].append(node)
    for path, target in symlinks.items():
        parent_path, name = os.path.split(path)
        parent = ensure_dir(parent_path or '/')
        node = {'kind': 'symlink', 'path': path, 'name': name,
                'parent': parent, 'children': [], 'target': target}
        nodes[path] = node
        parent['children'].append(node)

    ordered = [nodes['/']] + sorted(
        (node for path, node in nodes.items() if path != '/'),
        key=lambda node: node['path'])
    type_id = {'dir': 1, 'file': 2, 'symlink': 3}
    for ino, node in enumerate(ordered, 1):
        node['ino'] = ino
        node['type'] = type_id[node['kind']]

    image = bytearray(96)       # superblock placeholder
    for node in ordered:
        if node['kind'] != 'file':
            continue
        data = node['data']
        blocks = []
        start = len(image)
        for offset in range(0, len(data), block_size):
            chunk = data[offset:offset + block_size]
            if not chunk:
                continue
            compressed = zlib.compress(chunk, 9)
            blocks.append(len(compressed))
            image += compressed
        node['blocks_start'] = start if blocks else 0
        node['block_list'] = blocks

    inode_pos = 0
    for node in ordered:
        node['inode_pos'] = inode_pos
        if node['kind'] == 'dir':
            inode_pos += 32
        elif node['kind'] == 'file':
            inode_pos += 32 + 4 * len(node['block_list'])
        else:
            target = node['target'].encode('utf-8')
            inode_pos += 24 + len(target)

    dir_stream = bytearray()
    for node in ordered:
        if node['kind'] != 'dir':
            continue
        node['listing_offset'] = len(dir_stream)
        children = sorted(node['children'], key=lambda child: child['name'])
        parts = []
        for start in range(0, len(children), 256):
            group = children[start:start + 256]
            if not group:
                continue
            # start_block=0: every inode lives in the single inode block.
            parts.append(struct.pack('<III', len(group) - 1, 0,
                                     node['ino']))
            for child in group:
                name_bytes = child['name'].encode('utf-8')
                parts.append(struct.pack(
                    '<HHHH',
                    child['inode_pos'] & 0xFFFF,
                    child['ino'] & 0xFFFF,
                    child['type'],
                    len(name_bytes) - 1) + name_bytes)
        listing = b''.join(parts)
        dir_stream += listing
        node['dir_file_size'] = len(listing) + 3

    inode_data = bytearray()
    for node in ordered:
        assert len(inode_data) == node['inode_pos']
        if node['kind'] == 'dir':
            mode = 0o755
        elif node['kind'] == 'file':
            mode = 0o755
        else:
            mode = 0o777
        inode_data += struct.pack(
            '<HHHHII', node['type'], mode, 0, 0, 0, node['ino'])
        if node['kind'] == 'dir':
            parent_ino = (node['parent']['ino'] if node['parent']
                          else node['ino'])
            inode_data += struct.pack(
                '<IIHHI', 0, 2, node['dir_file_size'],
                node['listing_offset'], parent_ino)
        elif node['kind'] == 'file':
            inode_data += struct.pack(
                '<IIII', node['blocks_start'], _SQUASHFS_INVALID_FRAG,
                0, len(node['data']))
            if node['block_list']:
                inode_data += struct.pack(
                    '<' + 'I' * len(node['block_list']),
                    *node['block_list'])
        else:
            target = node['target'].encode('utf-8')
            inode_data += struct.pack('<II', 1, len(target)) + target

    # The reader's inode windows are pos+64; pad so no read walks past
    # the end of the inode metadata block into the directory table.
    if len(inode_data) < 1024:
        inode_data += b'\x00' * (1024 - len(inode_data))
    if len(inode_data) > 8192:
        raise ValueError('inode metadata exceeds one squashfs block')

    inode_table_start = len(image)
    image += _sqfs_meta_block(bytes(inode_data))
    directory_table_start = len(image)
    image += _sqfs_meta_block(bytes(dir_stream))
    bytes_used = len(image)
    root = nodes['/']
    root_ref = root['inode_pos']      # inode block offset is 0
    superblock = struct.pack(
        '<IIIIIHHHHHHQQQQQQQQ',
        _SQUASHFS_MAGIC,
        len(ordered),
        0,                              # mkfs_time (deterministic)
        block_size,
        0,                              # fragment_count
        1,                              # compression: gzip (zlib)
        block_size.bit_length() - 1,    # block_log
        0,                              # flags
        0,                              # no_ids
        4, 0,                           # version major/minor
        root_ref,
        bytes_used,
        0, 0,                           # id table / xattrs
        inode_table_start,
        directory_table_start,
        0,                              # fragment table start
        0)                              # lookup table start
    image[0:96] = superblock
    return bytes(image)


_NVIM_ELF_PREFIX = make_elf_with_sections({
    '.upd_info': NVIM_UPD_INFO.encode('utf-8') + b'\x00'})
NVIM_SQUASHFS_OFFSET = len(_NVIM_ELF_PREFIX)

_FIXTURE_BYTES = None


def _hermetic_appimage_bytes() -> bytes:
    global _FIXTURE_BYTES
    if _FIXTURE_BYTES is None:
        _FIXTURE_BYTES = _NVIM_ELF_PREFIX + _build_hermetic_squashfs()
    return _FIXTURE_BYTES


def write_fixture(path: str) -> str:
    """Atomically materialize the hermetic AppImage fixture at `path`."""
    data = _hermetic_appimage_bytes()
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.fixture-', dir=directory)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
        os.chmod(tmp, 0o755)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


# ------------------------------------------------------------ local http

class _FixtureHandler(BaseHTTPRequestHandler):
    routes = {}  # {path: (status, headers, body)} set per server instance

    def _reply(self):
        route = self.routes.get(self.path)
        if route is None:
            body = b'not found'
            self.send_response(404)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)
            return
        if callable(route):
            # a route may be a callable receiving the handler (used for
            # slow/deferred bodies: it can branch on handler.command and
            # blocks inside itself before answering)
            route = route(self)
        status, headers, body = route
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        if not any(k.lower() == 'content-length' for k in headers):
            self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    do_GET = do_HEAD = _reply

    def log_message(self, format, *args):  # silence the test output
        pass


class FixtureHTTPServer:
    """Static-table HTTP server on 127.0.0.1:0 for hermetic network tests
    (update-source checks, --update downloads)."""

    def __init__(self, routes: dict):
        handler = type('RoutedHandler', (_FixtureHandler,), {'routes': routes})
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        daemon=True)
        self._thread.start()

    @property
    def routes(self) -> dict:
        """The live route table (mutable: add routes after start)."""
        return self.server.RequestHandlerClass.routes

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f'http://{host}:{port}'

    def url(self, path: str) -> str:
        return self.base_url + path

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)
