# test_cli_launches.py — CLI tests for --scan-launched and
# --dismiss-launch, including the persisted dismissal document.
#
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.

import io
import json
import os
import stat
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import FakeXDGTestCase

from omarchy_appimage import cli, launch_watch

APPIMAGE_BYTES = (b'\x7fELF\x02\x01\x01\x00\x41\x49\x02padding')


class LaunchCliTests(FakeXDGTestCase):
    def put_appimage(self, name: str = 'foo.AppImage') -> str:
        return self.put_fake_appimage(os.path.join('Apps', name),
                                      APPIMAGE_BYTES)

    def state_path(self) -> str:
        return os.path.join(self.state_home, 'io.github.glasschan.appimage',
                            'dismissed-launches.json')

    def _run_scan_launched(self, launches, *argv):
        """Run --scan-launched in-process with a mocked scan result."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(launch_watch, 'scan_launches',
                               return_value=launches):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(['main.py', '--scan-launched', *argv])
        return code, out.getvalue(), err.getvalue()

    def test_scan_launched_json_shape(self):
        launches = [
            {'path': '/opt/Foo.AppImage', 'name': 'Foo.AppImage',
             'pid': 4242, 'started': 777},
            {'path': '/opt/Bar.AppImage', 'name': 'Bar.AppImage',
             'pid': 99, 'started': 123},
        ]
        code, out, err = self._run_scan_launched(launches, '--json')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {
            'schema_version': 1,
            'launches': [
                {'path': '/opt/Foo.AppImage', 'name': 'Foo.AppImage',
                 'pid': 4242, 'started': 777},
                {'path': '/opt/Bar.AppImage', 'name': 'Bar.AppImage',
                 'pid': 99, 'started': 123},
            ],
        })

    def test_scan_launched_plain_text(self):
        launches = [
            {'path': '/opt/Foo.AppImage', 'name': 'Foo.AppImage',
             'pid': 4242, 'started': 777},
            {'path': '/opt/Bar.AppImage', 'name': 'Bar.AppImage',
             'pid': 99, 'started': 123},
        ]
        code, out, err = self._run_scan_launched(launches)
        self.assertEqual(code, 0, err)
        self.assertEqual(out,
                         '4242\t/opt/Foo.AppImage\n'
                         '99\t/opt/Bar.AppImage\n')

    def test_scan_launched_empty_json(self):
        code, out, err = self._run_scan_launched([], '--json')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {
            'schema_version': 1,
            'launches': [],
        })

    def test_scan_launched_empty_plain_text(self):
        code, out, err = self._run_scan_launched([])
        self.assertEqual(code, 0, err)
        self.assertEqual(out, '')

    # (kept below as a real subprocess: unknown-option handling has no
    # /proc dependency)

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
