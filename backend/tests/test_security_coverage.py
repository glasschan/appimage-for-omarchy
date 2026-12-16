# test_security_coverage.py — behavioral security-regression coverage.
#
# Derived from GearLever (c) mijorus, GPL-3.0. Test suite written for
# this plugin.
#
# The old manifest matched test-function names against scenario slugs and
# the gate-script tests asserted regex text existed in the script: an
# empty test with a lucky name passed, and a broken gate rule still looked
# covered. These tests instead run the real scripts/ci/security-gates.sh
# against small synthetic repository trees (one clean baseline, one
# adversarial mutation per rule) and exercise the runtime security guards
# directly against adversarial inputs.

import email.message
import io
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from helpers import FakeXDGTestCase

from omarchy_appimage import (exec_scale, extractor, launch, net, procs,
                              updaters, utils)
from omarchy_appimage.commands.envelope import appimage_provider
from omarchy_appimage.commands.exec_scale import cmd_exec_with_scale
from omarchy_appimage.commands.update import run_update
from omarchy_appimage.updaters import UpdateManagerChecker
from omarchy_appimage.install_writes import _resolve_install_names
from omarchy_appimage.squashfs import SquashfsError

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
SECURITY_GATES = REPO_ROOT / 'scripts' / 'ci' / 'security-gates.sh'


# --------------------------------------------------------------- gate fixtures
# A minimal tree that satisfies every invariant in security-gates.sh. Each
# adversarial test mutates one file and asserts the real script exits
# non-zero and names the rule it violated.

_SAFE_FIELD_QML = '''\
TextField {
  id: root
  readOnly: true

  function pasteArgs() {
    return ["/usr/bin/timeout", "1", "/usr/bin/wl-paste", "--no-newline", "--type", "text/plain"]
  }
}
'''

_CLEAN_TREE = {
    'backend/omarchy_appimage/constants.py': (
        "import os\n\n"
        "APP_ID = 'io.github.glasschan.appimage'\n\n"
        "def state_home():\n"
        "    return os.environ.get('XDG_STATE_HOME')\n"
    ),
    'backend/omarchy_appimage/provider.py': (
        "def install():\n"
        "    return None\n"
    ),
    'backend/omarchy_appimage/extractor.py': (
        "def extract():\n"
        "    return None\n"
    ),
    'backend/omarchy_appimage/net.py': (
        "def fetch(url):\n"
        "    return url\n"
    ),
    'backend/omarchy_appimage/utils.py': (
        "def run(argv):\n"
        "    return argv\n"
    ),
    # A valid multiline call whose timeout= keyword sits past the old
    # 6-line window: the gate must accept it.
    'backend/omarchy_appimage/clean_runner.py': (
        "import subprocess\n\n\n"
        "def run():\n"
        "    return subprocess.run(\n"
        "        ['/bin/true'],\n"
        "        stdout=subprocess.PIPE,\n"
        "        stderr=subprocess.PIPE,\n"
        "        input=b'',\n"
        "        text=True,\n"
        "        check=False,\n"
        "        timeout=5,\n"
        "    )\n"
    ),
    'backend/omarchy_appimage/launch.py': (
        "import os\n\n"
        "def go():\n"
        "    os.execve('/bin/true', ['/bin/true'], {})\n"
    ),
    'backend/omarchy_appimage/exec_scale.py': (
        "from . import launch\n\n"
        "MARKER = launch.DESKTOPINTEGRATION_ENV\n"
    ),
    'backend/omarchy_appimage/commands/exec_scale.py': (
        "from .. import exec_scale\n"
    ),
    'SafeTextField.qml': _SAFE_FIELD_QML,
    'Collector.qml': (
        "import QtQuick\n"
        "Item {\n"
        "    StdioCollector {\n"
        "        onRead: function(data) { console.log(data) }\n"
        "    }\n"
        "}\n"
    ),
    'Settings.qml': (
        "import QtQuick\n"
        "Item {\n"
        "    NumberField {\n"
        "        id: spinner\n"
        "    }\n\n"
        "    function wire(field) {\n"
        "        field.editable = false\n"
        "    }\n"
        "}\n"
    ),
}


class GateScriptBehaviorTests(unittest.TestCase):
    """Run the real dependency-free gate script against adversarial trees."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='security-gate-'))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self._populate_clean_tree()

    def _populate_clean_tree(self):
        for relative, content in _CLEAN_TREE.items():
            self._write(relative, content)

    def _reset_tree(self):
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)
        self._populate_clean_tree()

    def _write(self, relative: str, content: str):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def _run_gate(self):
        completed = subprocess.run(
            ['bash', str(SECURITY_GATES), str(self.root)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=30)
        return completed.returncode, completed.stdout + completed.stderr

    def _assert_gate_passes(self):
        returncode, output = self._run_gate()
        self.assertEqual(returncode, 0, output)
        self.assertIn('security-gates: PASS', output)
        self.assertNotIn('::error::[', output)

    def _assert_gate_rejects(self, rule: str):
        returncode, output = self._run_gate()
        self.assertNotEqual(returncode, 0, output)
        self.assertIn(f'::error::[{rule}]', output)
        self.assertIn('security-gates: FAILED', output)
        return output

    # ----------------------------------------------------------- baseline

    def test_clean_fixture_passes_the_whole_gate(self):
        self._assert_gate_passes()

    # -------------------------------------------------------- gate 1 rules

    def test_env_access_outside_constants_is_rejected(self):
        self._write('backend/omarchy_appimage/provider.py',
                    "import os\n\n"
                    "def install():\n"
                    "    return os.environ['XDG_STATE_HOME']\n")
        self._assert_gate_rejects('env-boundary')

    def test_direct_urllib_egress_is_rejected(self):
        self._write('backend/omarchy_appimage/direct.py',
                    "import urllib.request\n\n"
                    "def fetch(url):\n"
                    "    return urllib.request.urlopen(url)\n")
        self._assert_gate_rejects('egress')

    def test_non_atomic_copy_in_provider_is_rejected(self):
        self._write('backend/omarchy_appimage/provider.py',
                    "import shutil\n\n"
                    "def install():\n"
                    "    shutil.copyfile('/a', '/b')\n")
        self._assert_gate_rejects('atomic-install')

    def test_raw_subprocess_in_extractor_is_rejected(self):
        self._write('backend/omarchy_appimage/extractor.py',
                    "import subprocess\n\n"
                    "def extract():\n"
                    "    return subprocess.run(['/bin/true'], timeout=5)\n")
        self._assert_gate_rejects('bounded-subprocess')

    def test_subprocess_run_without_timeout_is_rejected(self):
        self._write('backend/omarchy_appimage/bad.py',
                    "import subprocess\n\n"
                    "def run():\n"
                    "    return subprocess.run(['/bin/true'])\n")
        output = self._assert_gate_rejects('bounded-subprocess')
        self.assertIn('without timeout=', output)

    def test_forbidden_subprocess_import_forms_are_rejected(self):
        for source in (
                "from subprocess import PIPE\n",
                "import subprocess as sp\n"):
            with self.subTest(source=source):
                self._reset_tree()
                self._write('backend/omarchy_appimage/bad.py', source)
                self._assert_gate_rejects('bounded-subprocess')

    def test_qml_collector_without_on_read_is_rejected(self):
        self._write('BrokenCollector.qml',
                    "Item {\n"
                    "    StdioCollector {\n"
                    "    }\n"
                    "}\n")
        self._assert_gate_rejects('qml-collector')

    def test_shell_source_builder_interpolating_runtime_dir_is_rejected(self):
        self._write('lib/shell.js',
                    "function pythonInstallCommand() {\n"
                    "    return runtimeDir\n"
                    "}\n")
        self._assert_gate_rejects('shell-source-constancy')

    def test_derived_launch_module_is_scanned(self):
        # A new module importing launch joins the derived launch path and
        # must be scanned even though it is not one of the pinned files.
        self._write('backend/omarchy_appimage/extra_launch.py',
                    "from . import launch\n\n"
                    "def go():\n"
                    "    return os.system('true')\n")
        self._assert_gate_rejects('launch-argv-constancy')

    def test_launch_path_shell_and_exec_vectors_are_rejected(self):
        cases = [
            ('shell=True',
             "import subprocess\n\n"
             "def go():\n"
             "    return subprocess.run(['/bin/true'], shell=True, "
             "timeout=5)\n"),
            ('os.system',
             "import os\n\n"
             "def go():\n"
             "    return os.system('true')\n"),
            ('sh -c argv pair',
             "def go():\n"
             "    return ['sh', '-c', 'true']\n"),
            ('os.exec family',
             "import os\n\n"
             "def go():\n"
             "    os.execv('/a', ['/a'])\n"),
        ]
        for label, source in cases:
            with self.subTest(label=label):
                self._reset_tree()
                self._write('backend/omarchy_appimage/launch.py', source)
                self._assert_gate_rejects('launch-argv-constancy')

    def test_desktopintegration_literal_outside_launch_is_rejected(self):
        self._write('backend/omarchy_appimage/exec_scale.py',
                    "from . import launch\n\n"
                    "MARKER = 'DESKTOPINTEGRATION=1'\n")
        self._assert_gate_rejects('launch-argv-constancy')

    def test_missing_known_launch_module_is_rejected(self):
        (self.root / 'backend/omarchy_appimage/commands/exec_scale.py').unlink()
        self._assert_gate_rejects('launch-argv-constancy')

    def test_editable_native_text_input_is_rejected(self):
        self._write('BadInput.qml',
                    "Item {\n"
                    "    TextField {\n"
                    "    }\n"
                    "}\n")
        self._assert_gate_rejects('qml-no-editable-input')

    def test_safe_field_contract_violations_are_rejected(self):
        cases = [
            ('readOnly cleared',
             _SAFE_FIELD_QML.replace('readOnly: true',
                                     'readOnly: false')),
            ('unbounded clipboard helper',
             _SAFE_FIELD_QML.replace('"/usr/bin/timeout", "1", ', '')),
        ]
        for label, content in cases:
            with self.subTest(label=label):
                self._reset_tree()
                self._write('SafeTextField.qml', content)
                self._assert_gate_rejects('qml-no-editable-input')

    def test_number_field_without_readonly_wire_is_rejected(self):
        self._write('UnwiredNumberField.qml',
                    "Item {\n"
                    "    NumberField {\n"
                    "    }\n"
                    "}\n")
        self._assert_gate_rejects('qml-no-editable-input')


# ------------------------------------------------------------ runtime probes

class _FakeResponse:
    """Minimal context-managed response for net.py unit probes."""

    def __init__(self, chunks=(), headers=None):
        self._chunks = list(chunks)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self, amount=-1):
        if not self._chunks:
            return b''
        chunk = self._chunks.pop(0)
        if amount is None or amount < 0:
            return chunk
        return chunk[:amount]


def _addr_info(ip: str, port: int = 0) -> list:
    family = socket.AF_INET6 if ':' in ip else socket.AF_INET
    return [(family, socket.SOCK_STREAM, 6, '', (ip, port))]


class RuntimeSecurityBehaviorTests(FakeXDGTestCase):
    """Direct adversarial probes for the runtime security guarantees the
    static gate cannot see."""

    # ----------------------------------------------------------- net.py

    def _redirect(self, location: str):
        req = urllib.request.Request(
            'https://releases.example/app.appimage')
        req.redirect_hops = 0
        headers = email.message.Message()
        headers['Location'] = location
        handler = net._ValidatingRedirectHandler()
        return handler.redirect_request(
            req, fp=None, code=302, msg='Found', headers=headers,
            newurl=location)

    def test_redirect_and_url_guards_reject_private_http_and_userinfo(self):
        with mock.patch.object(socket, 'getaddrinfo',
                               return_value=_addr_info('192.168.1.1')):
            with self.assertRaises(net.NetworkError):
                self._redirect('https://192.168.1.1/app.appimage')
        with self.assertRaises(net.NetworkError):
            self._redirect('http://releases.example/app.appimage')
        with self.assertRaises(net.NetworkError):
            net._validate_url('https://user:pass@example.com/app.appimage')
        with self.assertRaises(net.NetworkError):
            net._validate_url('http://releases.example/app.appimage')

    def test_whole_operation_deadline_and_slow_trickle(self):
        with self.assertRaisesRegex(net.NetworkError, 'deadline exceeded'):
            net._remaining_or_raise('https://x/f', time.monotonic() - 10,
                                    5, 'request')

        # A drip body that keeps returning data must still hit the
        # whole-request deadline, not just the per-read socket timeout.
        with mock.patch.object(
                net, '_open',
                return_value=_FakeResponse(chunks=[b'x'], headers={})), \
                mock.patch.object(net.time, 'monotonic',
                                  side_effect=[0.0, 0.1, 2.0]):
            with self.assertRaisesRegex(net.NetworkError,
                                        'deadline exceeded'):
                net.fetch_text('https://example.com/f.appimage', timeout=1)

        class _DripFP:
            def read(self, amount):
                return b'x' * amount

        req = urllib.request.Request('https://releases.example/a')
        req.timeout = 0.2
        ticks = iter([0.0, 0.01, 10.0, 10.0])
        with mock.patch.object(net.time, 'monotonic',
                               lambda: next(ticks)):
            with self.assertRaisesRegex(net.NetworkError,
                                        'drain deadline exceeded'):
                net._ValidatingRedirectHandler._drain_redirect_body(
                    _DripFP(), req)

    def test_garbage_content_length_is_coerced_to_unknown(self):
        response = SimpleNamespace(
            headers={'Content-Length': 'not-a-number'})
        self.assertIsNone(net._content_length(response))
        self.assertEqual(
            updaters._header_content_length({'content-length': 'garbage'}),
            0)
        self.assertEqual(
            updaters._header_content_length({'content-length': '123'}), 123)

    def test_byte_caps_and_download_deadline_leave_no_partial_file(self):
        url = 'https://example.com/f.appimage'
        dest = os.path.join(self.sandbox, 'partial.appimage')

        with mock.patch.object(
                net, '_open',
                return_value=_FakeResponse(chunks=[b'x' * 2048],
                                           headers={})):
            with self.assertRaises(net.NetworkError):
                net.fetch_text(url, max_bytes=1024)

        with mock.patch.object(
                net, '_open',
                return_value=_FakeResponse(chunks=[b'x' * 2048],
                                           headers={})):
            with self.assertRaises(net.NetworkError):
                net.download_to_file(url, dest, max_bytes=1024)
        self.assertFalse(os.path.exists(dest))

        with mock.patch.object(
                net, '_open',
                return_value=_FakeResponse(
                    headers={'Content-Length': '9999'})):
            with self.assertRaises(net.NetworkError):
                net.fetch_text(url, max_bytes=1024)

        with mock.patch.object(
                net, '_open', return_value=_FakeResponse(headers={})):
            with self.assertRaisesRegex(net.NetworkError,
                                        'deadline exceeded'):
                net.download_to_file(url, dest, deadline=0)
        self.assertFalse(os.path.exists(dest))

    def test_env_kill_switch_cannot_open_the_transport_guards(self):
        with mock.patch.dict(os.environ, {
                'OMARCHY_APPIMAGE_ALLOW_LOCAL_HTTP': '1'}):
            self.assertFalse(net._ALLOW_LOCAL_FOR_TESTS)
            with mock.patch.object(
                    socket, 'getaddrinfo',
                    return_value=_addr_info('127.0.0.1')):
                with self.assertRaises(net.NetworkError):
                    net.validate_remote_host('evil.example')
            with self.assertRaises(net.NetworkError):
                net._validate_url('http://127.0.0.1/f.appimage')

    # ------------------------------------------------------- verification

    def test_digest_mismatches_and_missing_digest_fail_closed(self):
        artifact = os.path.join(self.sandbox, 'artifact.appimage')
        Path(artifact).write_bytes(b'payload')
        manager = updaters.UpdateManager(el=None)
        with self.assertRaisesRegex(updaters.UpdateError,
                                    'sha256 digest'):
            manager._verify_sha256(artifact, '0' * 64)

        zsync = ('zsync: 0.6.2\n'
                 'Filename: f.appimage\n'
                 'SHA-1: ' + '0' * 40 + '\n'
                 'URL: https://example.com/f.appimage\n\n[x]')

        def fake_download(_url, dest, **_kwargs):
            Path(dest).write_bytes(b'different bytes')
            return len(b'different bytes')

        with mock.patch.object(updaters.net, 'fetch_text',
                               return_value=zsync), \
                mock.patch.object(updaters.net, 'download_to_file',
                                  side_effect=fake_download):
            with self.assertRaisesRegex(updaters.UpdateError, 'SHA-1'):
                updaters.download_zsync(
                    'https://example.com/f.appimage.zsync',
                    self.sandbox, updaters.POLICY_STRICT)

        with self.assertRaisesRegex(updaters.UpdateError,
                                    'no cryptographic digest'):
            updaters.download_plain(
                'https://example.com/f.appimage', self.sandbox,
                updaters.POLICY_STRICT)

        src = {'owner': 'owner', 'repo': 'repo', 'tag': 'v1',
               'filename': 'f.appimage',
               'url': 'https://example.com/f.appimage'}
        release = {'assets': [{'name': 'f.appimage',
                               'url': src['url']}]}
        with mock.patch.object(updaters.net, 'fetch_json',
                               return_value=release), \
                mock.patch.object(updaters.net,
                                  'download_to_file') as download:
            with self.assertRaisesRegex(updaters.UpdateError,
                                        'no sha256 digest'):
                updaters.download_github_asset(
                    src, self.sandbox, updaters.POLICY_REDUCED)
            download.assert_not_called()

    # ------------------------------------------------------- extraction

    def test_extraction_containment_quotas_and_icon_traversal(self):
        root = tempfile.mkdtemp(dir=self.sandbox, prefix='extract-')
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        os.symlink('/etc/passwd', os.path.join(root, 'evil.png'))
        Path(root, 'ok.png').write_bytes(b'ok')

        extractor._sanitize_extracted(root)
        self.assertFalse(os.path.lexists(os.path.join(root, 'evil.png')))
        self.assertTrue(os.path.exists(os.path.join(root, 'ok.png')))

        os.mkfifo(os.path.join(root, 'pipe'))
        source = extractor._DirSource(root)
        self.assertIsNone(source.read('/pipe'))

        self.assertEqual(
            extractor._safe_icon_base('../../etc/passwd.png'), '')
        with self.assertRaises(SquashfsError):
            extractor._enforce_quotas(extractor.MAX_EXTRACT_FILES + 1, 0)
        with self.assertRaises(SquashfsError):
            extractor._enforce_quotas(0, extractor.MAX_EXTRACT_BYTES + 1)

    # -------------------------------------------------- bounded execution

    def test_output_stream_bound_and_process_group_cleanup(self):
        result = utils.run_command(
            [sys.executable, '-c',
             'import sys; sys.stdout.write("a" * 30000)'],
            check=False, max_output_bytes=1024, timeout=10)
        self.assertEqual(len(result.stdout), 1024)
        self.assertEqual(result.stdout, b'a' * 1024)

        class _FakeProc:
            pid = 4242
            returncode = -signal.SIGKILL

            def __init__(self):
                self.stdout = io.BytesIO()
                self.stderr = io.BytesIO()
                self.waits = 0

            def wait(self, timeout=None):
                self.waits += 1
                if self.waits == 1:
                    raise subprocess.TimeoutExpired(['/bin/true'], timeout)
                return self.returncode

            def kill(self):
                pass

        proc = _FakeProc()
        with mock.patch.object(utils.subprocess, 'Popen',
                               return_value=proc), \
                mock.patch.object(utils.os, 'getpgid',
                                  return_value=999), \
                mock.patch.object(utils.os, 'killpg') as killpg:
            with self.assertRaises(subprocess.TimeoutExpired):
                utils.run_command(['/bin/true'], timeout=1)
        killpg.assert_called_once_with(999, signal.SIGKILL)

    # ----------------------------------------------------------- launch

    def test_launch_contract_argv_stamp_and_inherited_environment(self):
        self.assertEqual(
            launch.launch_argv('/apps/x.appimage', ['--flag', '%F']),
            ['env', 'DESKTOPINTEGRATION=1', '/apps/x.appimage',
             '--flag', '%F'])
        self.assertEqual(
            launch.panel_launch_argv('/apps/x.appimage', '--flag %U'),
            ['env', 'DESKTOPINTEGRATION=1', '/apps/x.appimage', '--flag'])

        inherited = {'PATH': '/bin', 'GDK_SCALE': '7'}
        self.assertEqual(
            exec_scale.exec_env(inherited, None,
                                extra_env={'DESKTOPINTEGRATION': '1'}),
            {'PATH': '/bin', 'GDK_SCALE': '7',
             'DESKTOPINTEGRATION': '1'})
        scaled = exec_scale.exec_env(
            {'PATH': '/bin'}, 2.0,
            extra_env={'DESKTOPINTEGRATION': '1'})
        self.assertEqual(scaled, {'PATH': '/bin', 'GDK_SCALE': '2',
                                  'DESKTOPINTEGRATION': '1'})

        seen = {}

        def fake_exec(image_path, arguments, environ=None, query=None,
                      extra_env=None):
            seen.update(image=image_path, arguments=arguments,
                        extra_env=extra_env)

        with mock.patch('omarchy_appimage.exec_scale.exec_with_scale',
                        fake_exec):
            cmd_exec_with_scale(['/opt/App.AppImage', '--flag', '%f'])
        self.assertEqual(seen['image'], '/opt/App.AppImage')
        self.assertEqual(seen['arguments'], ['--flag', '%f'])
        self.assertEqual(seen['extra_env'], {'DESKTOPINTEGRATION': '1'})

    # ------------------------------------------------------ update guard

    def test_running_guard_signals_nothing_without_grant_and_rechecks(self):
        self.install_fake_app()
        manager = mock.Mock(download_size=10)
        manager.is_update_available.return_value = True
        quit_report = {'signalled': [123], 'killed_with_sigkill': [],
                       'outcomes': {123: 'terminated'}, 'survived': []}
        quit_mock = mock.Mock(return_value=quit_report)

        with mock.patch.object(UpdateManagerChecker,
                               'check_url_for_app',
                               return_value=manager), \
                mock.patch.object(appimage_provider,
                                  'is_app_running',
                                  return_value=True), \
                mock.patch.object(appimage_provider,
                                  'update_from_url',
                                  return_value=mock.Mock(version='v2',
                                                         size=11)) as update_mock, \
                mock.patch.object(procs, 'quit_app', quit_mock):
            result = run_update('fakeapp')
            self.assertEqual(result.status, 'skipped-running')
            self.assertEqual(quit_mock.call_count, 0)
            self.assertEqual(update_mock.call_count, 0)

            captured = {}

            def fake_update(_manager, _el, keep_both=False,
                            progress_cb=None, before_replace=None):
                captured['before_replace'] = before_replace
                if before_replace is not None:
                    before_replace()
                return mock.Mock(version='v2', size=11)

            update_mock.side_effect = fake_update
            result = run_update('fakeapp', kill_running=True)
            self.assertEqual(result.status, 'updated')
            self.assertEqual(quit_mock.call_count, 2)
            self.assertIsNotNone(captured['before_replace'])
            self.assertEqual(result.force_quit,
                             {'count': 2, 'sigkill': False})

    # --------------------------------------------------- collision naming

    def test_collision_names_stay_flat_and_inside_managed_dir(self):
        hostile_name = '../../.config/autostart/evil'
        hostile_version = '1.0/../../../.config/autostart/evil'
        first = utils.remove_special_chars(
            hostile_name.lower().replace(' ', '_') + '.appimage').lower()
        filename, prefix = _resolve_install_names(
            'x.AppImage', hostile_name, '', [first])
        self.assertEqual(os.path.basename(filename), filename)
        self.assertNotIn('/', filename)
        self.assertEqual(os.path.basename(prefix), prefix)

        filename, prefix = _resolve_install_names(
            'x.AppImage', 'Evil App', hostile_version,
            ['evil_app.appimage'])
        self.assertEqual(os.path.basename(filename), filename)
        self.assertNotIn('/', filename)
        self.assertEqual(os.path.basename(prefix), prefix)


if __name__ == '__main__':
    unittest.main()
