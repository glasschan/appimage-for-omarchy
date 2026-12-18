# test_trash.py — FreeDesktop trash implementation tests.
#
# Derived from GearLever (c) mijorus, GPL-3.0. Test suite written for
# this plugin; integration behaviour verified against GearLever upstream.

import os
import unittest
import urllib.parse
from pathlib import Path

from helpers import FakeXDGTestCase

from omarchy_appimage import trash


class TrashTests(FakeXDGTestCase):
    def _make_file(self, name: str, content: bytes = b'x') -> str:
        path = os.path.join(self.sandbox, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_bytes(content)
        return path

    def test_trash_creates_layout_and_info(self):
        path = self._make_file('foo.appimage')
        dest = trash.send_to_trash(path)

        self.assertTrue(os.path.isfile(dest))
        self.assertTrue(dest.startswith(self.trash_files))
        self.assertFalse(os.path.exists(path))

        info_path = os.path.join(self.trash_info, 'foo.appimage.trashinfo')
        self.assertTrue(os.path.isfile(info_path))
        with open(info_path) as f:
            content = f.read()
        self.assertIn('[Trash Info]', content)
        self.assertIn('Path=' + path, content)
        # DeletionDate must be ISO YYYY-MM-DDThh:mm:ss
        import re
        match = re.search(r'DeletionDate=(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})',
                          content)
        self.assertIsNotNone(match)

    def test_path_percent_encoded(self):
        path = self._make_file('sp ace+&file.appimage')
        trash.send_to_trash(path)
        info_path = os.path.join(self.trash_info,
                                 'sp ace+&file.appimage.trashinfo')
        with open(info_path) as f:
            content = f.read()
        expected = urllib.parse.quote(path, safe='/')
        self.assertIn(f'Path={expected}', content)

    def test_name_collision_gets_suffix(self):
        first = self._make_file('foo.appimage', b'one')
        second = self._make_file('sub/foo.appimage', b'two')
        trash.send_to_trash(first)
        dest2 = trash.send_to_trash(second)

        self.assertEqual(os.path.basename(dest2), 'foo.appimage.2')
        self.assertTrue(os.path.isfile(os.path.join(
            self.trash_info, 'foo.appimage.2.trashinfo')))

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            trash.send_to_trash(os.path.join(self.sandbox, 'nope.appimage'))

    def test_trash_root_respects_xdg(self):
        self.assertEqual(trash.trash_root(),
                         os.path.join(self.data_home, 'Trash'))


class RestoreFromTrashTests(FakeXDGTestCase):
    """`restore_from_trash` must be a safe inverse of `send_to_trash`:
    direct child of Trash/files only, regular file or symlink only, an
    absolute original outside the Trash, no clobbering, and the matching
    .trashinfo removed only after a successful move back."""

    def _make_file(self, name: str, content: bytes = b'x') -> str:
        path = os.path.join(self.sandbox, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_bytes(content)
        return path

    def test_restore_round_trip_preserves_bytes_and_removes_info(self):
        content = b'\x7fELF\x02\x01\x01\x00\x41\x49\x02payload\x00bytes'
        original = self._make_file('foo.appimage', content)
        dest = trash.send_to_trash(original)
        info_path = os.path.join(self.trash_info,
                                 'foo.appimage.trashinfo')
        self.assertTrue(os.path.isfile(info_path))

        result = trash.restore_from_trash(dest, original)

        self.assertEqual(result, original)
        self.assertEqual(Path(original).read_bytes(), content)
        self.assertFalse(os.path.lexists(dest))
        self.assertFalse(os.path.exists(info_path))

    def test_restore_refuses_trashed_path_outside_trash_files(self):
        original = os.path.join(self.sandbox, 'restored.appimage')

        outside = self._make_file('outside.appimage', b'x')
        with self.assertRaises((ValueError, OSError)):
            trash.restore_from_trash(outside, original)
        self.assertTrue(os.path.isfile(outside))
        self.assertFalse(os.path.exists(original))

        nested_dir = os.path.join(self.trash_files, 'nested')
        os.makedirs(nested_dir, exist_ok=True)
        nested = os.path.join(nested_dir, 'nested.appimage')
        Path(nested).write_bytes(b'x')
        with self.assertRaises((ValueError, OSError)):
            trash.restore_from_trash(nested, original)
        self.assertTrue(os.path.isfile(nested))
        self.assertFalse(os.path.exists(original))

    def test_restore_refuses_existing_destination(self):
        original = self._make_file('foo.appimage', b'old')
        dest = trash.send_to_trash(original)
        Path(original).write_bytes(b'new')

        with self.assertRaises(FileExistsError):
            trash.restore_from_trash(dest, original)

        self.assertEqual(Path(original).read_bytes(), b'new')
        self.assertTrue(os.path.isfile(dest))

    def test_restore_refuses_missing_parent(self):
        original = self._make_file('foo.appimage', b'x')
        dest = trash.send_to_trash(original)
        missing_parent_target = os.path.join(
            self.sandbox, 'missing-parent', 'foo.appimage')

        with self.assertRaises((ValueError, OSError)):
            trash.restore_from_trash(dest, missing_parent_target)

        self.assertFalse(os.path.exists(missing_parent_target))
        self.assertTrue(os.path.isfile(dest))

    def test_restore_refuses_directory_and_fifo_entries(self):
        os.makedirs(self.trash_files, exist_ok=True)
        dir_entry = os.path.join(self.trash_files, 'dir.appimage')
        os.makedirs(dir_entry, exist_ok=True)
        dir_target = os.path.join(self.sandbox, 'restored-dir')
        with self.assertRaises((ValueError, OSError)):
            trash.restore_from_trash(dir_entry, dir_target)
        self.assertTrue(os.path.isdir(dir_entry))
        self.assertFalse(os.path.exists(dir_target))

        fifo_entry = os.path.join(self.trash_files, 'pipe.appimage')
        os.mkfifo(fifo_entry)
        fifo_target = os.path.join(self.sandbox, 'restored-fifo')
        with self.assertRaises((ValueError, OSError)):
            trash.restore_from_trash(fifo_entry, fifo_target)
        self.assertTrue(os.path.lexists(fifo_entry))
        self.assertFalse(os.path.exists(fifo_target))

    def test_restore_requires_absolute_original_outside_trash(self):
        original = self._make_file('foo.appimage', b'x')
        dest = trash.send_to_trash(original)

        with self.assertRaises((ValueError, OSError)):
            trash.restore_from_trash(dest, 'relative/foo.appimage')
        self.assertTrue(os.path.isfile(dest))

        inside_trash = os.path.join(self.trash_files, 'again.appimage')
        with self.assertRaises((ValueError, OSError)):
            trash.restore_from_trash(dest, inside_trash)
        self.assertTrue(os.path.isfile(dest))

    def test_restore_symlink_preserves_link_and_target(self):
        target = self._make_file('real-target.txt', b'target')
        link = os.path.join(self.sandbox, 'link.appimage')
        os.symlink(target, link)
        dest = trash.send_to_trash(link)

        result = trash.restore_from_trash(dest, link)

        self.assertEqual(result, link)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.readlink(link), target)
        self.assertEqual(Path(target).read_bytes(), b'target')
        self.assertFalse(os.path.lexists(dest))
        self.assertFalse(os.path.exists(
            os.path.join(self.trash_info, 'link.appimage.trashinfo')))


if __name__ == '__main__':
    unittest.main()
