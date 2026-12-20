# test_launch_watch.py — running-AppImage discovery, dismissal identity
# and the persisted dismissal store (launch_watch.py).
#
# Every test builds a fake /proc tree: numeric pid directories whose `exe`
# symlinks point at hermetic AppImage fixtures (type-2 magic) or at
# non-AppImage files, plus the `stat` line carrying the starttime field.
#
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.

import json
import os
import stat
import unittest
from pathlib import Path

from helpers import FakeXDGTestCase

from omarchy_appimage import launch_watch

APPIMAGE_BYTES = (b'\x7fELF\x02\x01\x01\x00\x41\x49\x02padding')
NON_APPIMAGE_ELF_BYTES = b'\x7fELF\x02\x01\x01\x00' + b'\x00' * 64
PLAIN_BYTES = b'plain text, not an ELF binary\n'


def stat_line(pid: int, started: int, comm: str = 'appimage') -> str:
    """A realistic /proc/<pid>/stat: `pid (comm) state ... starttime ...`
    with field 22 (the 20th token after the closing paren) set to
    `started` and enough trailing fields to look like a real stat line."""
    # fields 3..22: state, ppid, pgrp, session, tty_nr, tpgid, flags,
    # minflt, cminflt, majflt, cmajflt, utime, stime, cutime, cstime,
    # priority, nice, num_threads, itrealvalue, starttime
    rest = ['S'] + ['1'] * 18 + [str(started)]
    rest += ['0'] * 30
    return f'{pid} ({comm}) ' + ' '.join(rest) + '\n'


class LaunchWatchTestCase(FakeXDGTestCase):
    def appimage(self, relpath: str | None = 'Apps/foo.AppImage') -> str:
        if relpath is None:
            relpath = 'Apps/foo.AppImage'
        return self.put_fake_appimage(relpath, APPIMAGE_BYTES)

    def proc_root(self) -> str:
        root = os.path.join(self.sandbox, 'proc')
        os.makedirs(root, exist_ok=True)
        return root

    def add_proc(self, root: str, pid: int, exe=None,
                 started: int = 123456789, comm: str = 'appimage',
                 write_stat: bool = True) -> str:
        d = os.path.join(root, str(pid))
        os.makedirs(d, exist_ok=True)
        if exe is not None:
            os.symlink(exe, os.path.join(d, 'exe'))
        if write_stat:
            Path(d, 'stat').write_text(stat_line(pid, started, comm))
        return d

    def state_file(self) -> str:
        return os.path.join(self.state_home, 'io.github.glasschan.appimage',
                            'dismissed-launches.json')

    def write_apps_ini(self, sections: dict) -> None:
        lines = []
        for section, values in sections.items():
            lines.append(f'[{section}]')
            for key, value in values.items():
                lines.append(f'{key} = {value}')
            lines.append('')
        path = os.path.join(self.config_home,
                            'io.github.glasschan.appimage', 'apps.ini')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_text('\n'.join(lines))


class ScanLaunchesTests(LaunchWatchTestCase):
    def test_scan_finds_running_appimage(self):
        app = self.appimage()
        root = self.proc_root()
        self.add_proc(root, 4201, app, started=987654321, comm='foo')

        launches = launch_watch.scan_launches(root)

        self.assertEqual(launches, [{
            'path': os.path.realpath(app),
            'name': 'foo.AppImage',
            'pid': 4201,
            'started': 987654321,
        }])

    def test_scan_skips_invalid_exe_entries(self):
        root = self.proc_root()
        app = self.appimage()
        elf = os.path.join(self.sandbox, 'plain-elf')
        Path(elf).write_bytes(NON_APPIMAGE_ELF_BYTES)
        plain = os.path.join(self.sandbox, 'plain.txt')
        Path(plain).write_bytes(PLAIN_BYTES)
        directory = os.path.join(self.sandbox, 'somedir')
        os.makedirs(directory)

        self.add_proc(root, 4301, elf)                    # plain ELF
        self.add_proc(root, 4302, plain)                  # plain file
        self.add_proc(root, 4303, app + ' (deleted)')     # deleted target
        self.add_proc(root, 4304, None)                   # missing exe
        self.add_proc(root, 4305, 'relative/foo.AppImage')  # relative exe
        self.add_proc(root, 4306, directory)              # non-regular target
        self.add_proc(root, 4307, app + '-does-not-exist')  # broken symlink

        self.assertEqual(launch_watch.scan_launches(root), [])

    def test_scan_skips_non_numeric_entries(self):
        root = self.proc_root()
        os.makedirs(os.path.join(root, 'self'))
        Path(root, 'version').write_text('Linux version 6.0\n')
        self.assertEqual(launch_watch.scan_launches(root), [])

    def test_scan_skips_integrated_apps_by_realpath(self):
        real = self.appimage('Apps/integrated-real.AppImage')
        link = os.path.join(self.sandbox, 'Apps', 'integrated-link.AppImage')
        os.symlink(real, link)
        other = self.appimage('Apps/other.AppImage')

        self.write_apps_ini({
            'app.11111111111111111111111111111111': {
                'name': 'Integrated Link',
                'appimage_path': link,
            },
            'app.22222222222222222222222222222222': {
                'name': 'Integrated File Path',
                'file_path': other,
            },
        })

        root = self.proc_root()
        self.add_proc(root, 4401, real, started=1001)
        self.add_proc(root, 4402, other, started=1002)

        # Both integrated apps are filtered even though the first exe
        # resolves through a symlink and the records use different keys.
        self.assertEqual(launch_watch.scan_launches(root), [])

    def test_scan_keeps_an_unintegrated_app_next_to_integrated_ones(self):
        integrated = self.appimage('Apps/integrated.AppImage')
        running = self.appimage('Apps/running.AppImage')
        self.write_apps_ini({
            'app.11111111111111111111111111111111': {
                'name': 'Integrated',
                'appimage_path': integrated,
            },
        })
        root = self.proc_root()
        self.add_proc(root, 4411, integrated, started=111)
        self.add_proc(root, 4412, running, started=222)

        self.assertEqual(launch_watch.scan_launches(root), [{
            'path': os.path.realpath(running),
            'name': 'running.AppImage',
            'pid': 4412,
            'started': 222,
        }])

    def test_scan_skips_own_pid(self):
        app = self.appimage()
        root = self.proc_root()
        self.add_proc(root, os.getpid(), app, started=333)
        self.add_proc(root, 4501, app, started=444)

        launches = launch_watch.scan_launches(root)
        self.assertEqual(launches, [{
            'path': os.path.realpath(app),
            'name': 'foo.AppImage',
            'pid': 4501,
            'started': 444,
        }])

    def test_scan_reports_zero_starttime_when_stat_is_unreadable(self):
        app = self.appimage()
        root = self.proc_root()
        self.add_proc(root, 4510, app, write_stat=False)

        self.assertEqual(launch_watch.scan_launches(root), [{
            'path': os.path.realpath(app),
            'name': 'foo.AppImage',
            'pid': 4510,
            'started': 0,
        }])

    def test_scan_dedupes_by_realpath_keeping_lowest_pid_and_sorts_by_path(
            self):
        b = self.appimage('Apps/b.AppImage')
        a = self.appimage('Apps/a.AppImage')
        root = self.proc_root()
        self.add_proc(root, 4603, b, started=30)
        self.add_proc(root, 4602, a, started=20)
        self.add_proc(root, 4601, a, started=10)
        self.add_proc(root, 4604, a, started=40)

        launches = launch_watch.scan_launches(root)

        self.assertEqual([
            (e['path'], e['name'], e['pid']) for e in launches
        ], [
            (os.path.realpath(a), 'a.AppImage', 4601),
            (os.path.realpath(b), 'b.AppImage', 4603),
        ])

    def test_scan_missing_proc_root_returns_empty(self):
        missing = os.path.join(self.sandbox, 'no-such-proc')
        self.assertEqual(launch_watch.scan_launches(missing), [])

    def test_scan_empty_proc_root_returns_empty(self):
        self.assertEqual(launch_watch.scan_launches(self.proc_root()), [])


class DismissLaunchTests(LaunchWatchTestCase):
    def test_dismiss_persists_identity_and_scan_skips_it(self):
        app = self.appimage()
        root = self.proc_root()
        self.add_proc(root, 4701, app, started=111)

        self.assertEqual(len(launch_watch.scan_launches(root)), 1)

        returned = launch_watch.dismiss_launch(app)
        self.assertEqual(returned, os.path.realpath(app))
        st = os.stat(app)
        self.assertEqual(launch_watch.load_dismissed(), {
            os.path.realpath(app): {
                'mtime_ns': st.st_mtime_ns,
                'size': st.st_size,
            },
        })
        self.assertEqual(launch_watch.scan_launches(root), [])

    def test_changed_mtime_makes_scan_offer_the_launch_again(self):
        app = self.appimage()
        root = self.proc_root()
        self.add_proc(root, 4711, app, started=111)
        launch_watch.dismiss_launch(app)
        self.assertEqual(launch_watch.scan_launches(root), [])

        st = os.stat(app)
        os.utime(app, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))

        launches = launch_watch.scan_launches(root)
        self.assertEqual(len(launches), 1)
        self.assertEqual(launches[0]['path'], os.path.realpath(app))

    def test_changed_size_makes_scan_offer_the_launch_again(self):
        app = self.appimage()
        root = self.proc_root()
        self.add_proc(root, 4721, app, started=111)
        launch_watch.dismiss_launch(app)
        self.assertEqual(launch_watch.scan_launches(root), [])

        st = os.stat(app)
        Path(app).write_bytes(APPIMAGE_BYTES + b'x')
        # Keep mtime identical so only the size identity differs.
        os.utime(app, ns=(st.st_atime_ns, st.st_mtime_ns))

        launches = launch_watch.scan_launches(root)
        self.assertEqual(len(launches), 1)
        self.assertEqual(launches[0]['path'], os.path.realpath(app))

    def test_corrupt_dismissed_json_is_tolerated_as_empty(self):
        app = self.appimage()
        root = self.proc_root()
        self.add_proc(root, 4731, app, started=111)
        launch_watch.dismiss_launch(app)
        self.assertEqual(launch_watch.scan_launches(root), [])

        Path(self.state_file()).write_text('{not valid json')

        self.assertEqual(launch_watch.load_dismissed(), {})
        self.assertEqual(len(launch_watch.scan_launches(root)), 1)

    def test_missing_dismissed_file_loads_empty(self):
        self.assertEqual(launch_watch.load_dismissed(), {})

    def test_dismiss_missing_or_non_regular_raises(self):
        missing = os.path.join(self.sandbox, 'missing.AppImage')
        with self.assertRaises(OSError):
            launch_watch.dismiss_launch(missing)
        directory = os.path.join(self.sandbox, 'dir.AppImage')
        os.makedirs(directory)
        with self.assertRaises(OSError):
            launch_watch.dismiss_launch(directory)

    def test_dismiss_returns_realpath_for_a_symlink(self):
        app = self.appimage()
        link = os.path.join(self.sandbox, 'link.AppImage')
        os.symlink(app, link)
        self.assertEqual(launch_watch.dismiss_launch(link),
                         os.path.realpath(app))


class SaveDismissedTests(LaunchWatchTestCase):
    def test_save_prunes_nonexistent_and_caps_at_200(self):
        entries = {}
        created = []
        for i in range(205):
            path = os.path.join(self.sandbox, f'files/a-{i:03d}.AppImage')
            os.makedirs(os.path.dirname(path), exist_ok=True)
            Path(path).write_bytes(APPIMAGE_BYTES)
            created.append(os.path.realpath(path))
            st = os.stat(path)
            entries[os.path.realpath(path)] = {
                'mtime_ns': st.st_mtime_ns,
                'size': st.st_size,
            }
        missing = os.path.join(self.sandbox, 'files', 'gone.AppImage')
        entries[missing] = {'mtime_ns': 1, 'size': 2}

        launch_watch.save_dismissed(entries)
        loaded = launch_watch.load_dismissed()

        self.assertEqual(len(loaded), 200)
        self.assertNotIn(missing, loaded)
        for key, value in loaded.items():
            self.assertIn(key, created)
            self.assertIsInstance(value['mtime_ns'], int)
            self.assertIsInstance(value['size'], int)

        doc = json.loads(Path(self.state_file()).read_text())
        self.assertEqual(doc['schema_version'], 1)
        self.assertIsInstance(doc['dismissed'], dict)
        self.assertEqual(stat.S_IMODE(os.stat(self.state_file()).st_mode),
                         0o600)

    def test_save_then_load_roundtrip(self):
        app = self.appimage()
        st = os.stat(app)
        expected = {os.path.realpath(app): {
            'mtime_ns': st.st_mtime_ns,
            'size': st.st_size,
        }}
        launch_watch.save_dismissed(expected)
        self.assertEqual(launch_watch.load_dismissed(), expected)


if __name__ == '__main__':
    unittest.main()
