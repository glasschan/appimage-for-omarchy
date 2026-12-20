# test_cli_launches.py — CLI tests for --scan-launched and
# --dismiss-launch, including the persisted dismissal document.
#
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.

import json
import os
import stat
import unittest
from pathlib import Path

from helpers import FakeXDGTestCase

APPIMAGE_BYTES = (b'\x7fELF\x02\x01\x01\x00\x41\x49\x02padding')


class LaunchCliTests(FakeXDGTestCase):
    def put_appimage(self, name: str = 'foo.AppImage') -> str:
        return self.put_fake_appimage(os.path.join('Apps', name),
                                      APPIMAGE_BYTES)

    def state_path(self) -> str:
        return os.path.join(self.state_home, 'io.github.glasschan.appimage',
                            'dismissed-launches.json')

    def test_scan_launched_json_shape(self):
        result = self.run_cli('--scan-launched', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)

        self.assertEqual(payload['schema_version'], 1)
        self.assertIsInstance(payload['launches'], list)
        for entry in payload['launches']:
            self.assertEqual(set(entry),
                             {'path', 'name', 'pid', 'started'})
            self.assertIsInstance(entry['path'], str)
            self.assertTrue(entry['path'].startswith('/'))
            self.assertIsInstance(entry['name'], str)
            self.assertIsInstance(entry['pid'], int)
            self.assertIsInstance(entry['started'], int)

    def test_scan_launched_plain_text(self):
        result = self.run_cli('--scan-launched')
        self.assertEqual(result.returncode, 0, result.stderr)
        for line in result.stdout.splitlines():
            pid, sep, path = line.partition('\t')
            self.assertEqual(sep, '\t', line)
            self.assertTrue(pid.isdigit(), line)
            self.assertTrue(path.startswith('/'), line)

    def test_scan_launched_unknown_flag_exit_2(self):
        result = self.run_cli('--scan-launched', '--bogus', '--json')
        self.assertEqual(result.returncode, 2)

    def test_dismiss_launch_json_success_and_state_file(self):
        app = self.put_appimage()
        real = os.path.realpath(app)

        result = self.run_cli('--dismiss-launch', app, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            'schema_version': 1,
            'result': 'dismissed',
            'path': real,
        })

        state_path = self.state_path()
        doc = json.loads(Path(state_path).read_text())
        self.assertEqual(doc['schema_version'], 1)
        self.assertEqual(list(doc['dismissed']), [real])
        st = os.stat(app)
        self.assertEqual(doc['dismissed'][real], {
            'mtime_ns': st.st_mtime_ns,
            'size': st.st_size,
        })
        self.assertEqual(stat.S_IMODE(os.stat(state_path).st_mode), 0o600)

    def test_dismiss_launch_json_reports_realpath_for_symlink(self):
        app = self.put_appimage()
        link = os.path.join(self.sandbox, 'link.AppImage')
        os.symlink(app, link)

        result = self.run_cli('--dismiss-launch', link, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['path'],
                         os.path.realpath(app))

    def test_dismiss_launch_missing_argument_exit_2(self):
        result = self.run_cli('--dismiss-launch', '--json')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['result'], 'error')

    def test_dismiss_launch_extra_argument_exit_2(self):
        app = self.put_appimage()
        result = self.run_cli('--dismiss-launch', app, 'extra', '--json')
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['result'], 'error')

    def test_dismiss_launch_nonexistent_path_exit_1(self):
        missing = os.path.join(self.sandbox, 'missing.AppImage')
        result = self.run_cli('--dismiss-launch', missing, '--json')
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertEqual(payload['result'], 'error')
        self.assertIn('error', payload)

    def test_dismiss_launch_plain_text(self):
        app = self.put_appimage()
        result = self.run_cli('--dismiss-launch', app)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         f'Dismissed launches of {os.path.realpath(app)}')


if __name__ == '__main__':
    unittest.main()
