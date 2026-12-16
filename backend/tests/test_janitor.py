# test_janitor.py — janitor sweep tests (ticket 03).
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
#
# Test suite written for this plugin. Covers: job-document ageing
# (terminal/interrupted past the acknowledgement window removed with
# their log; active documents never touched; corrupt documents age out
# from their mtime), the orphan `appimage-update-*` grace-window rule
# (effective mtime, prefix scoping, symlink skipping), and the two
# production hooks (--list-installed, async job start in the parent) via
# the in-process cmd_* seam the suite already uses.

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

import helpers
from helpers import FakeXDGTestCase
from cli_support import InProcessCliMixin
from test_icon import build_png, chunk_types

from omarchy_appimage import extractor, icon, janitor, jobs
from omarchy_appimage.commands import jobs as jobs_commands
from omarchy_appimage.commands.listing import cmd_list_installed
from omarchy_appimage.commands.update import cmd_update

WINDOW = janitor.JOB_ACK_WINDOW_SECONDS
GRACE = janitor.UPDATE_TEMP_GRACE_SECONDS


def _dead_pid() -> int:
    """A pid that is definitely reaped (test_jobs.py pattern)."""
    proc = subprocess.Popen([sys.executable, '-c', 'pass'])
    proc.wait()
    return proc.pid


class _DocSeedMixin:
    """Seeding helpers for the sandbox jobs dir."""

    def _write_doc_file(self, stem: str, doc) -> str:
        os.makedirs(self.plugin_jobs_dir, exist_ok=True)
        path = os.path.join(self.plugin_jobs_dir, stem + '.json')
        Path(path).write_text(json.dumps(doc) if doc is not None
                              else '{nope')  # None seeds a corrupt document
        return path

    def _write_log_file(self, stem: str) -> str:
        os.makedirs(self.plugin_jobs_dir, exist_ok=True)
        path = os.path.join(self.plugin_jobs_dir, stem + '.log')
        Path(path).write_bytes(b'job log line\n')
        return path

    def _doc(self, phase='downloading', pid=None, heartbeat=None):
        return {
            'schema_version': jobs.JOB_SCHEMA_VERSION,
            'desktop_id': 'fakeapp.desktop',
            'phase': phase,
            'pid': os.getpid() if pid is None else pid,
            'heartbeat': time.time() if heartbeat is None else heartbeat,
        }


class JanitorDocumentTests(_DocSeedMixin, FakeXDGTestCase):
    """sweep_job_documents: the acknowledgement-window rules."""

    def test_fresh_terminal_document_and_log_survive(self):
        fresh = time.time() - (WINDOW // 2)
        self._write_doc_file('fakeapp', self._doc(phase='done',
                                                  heartbeat=fresh))
        self._write_log_file('fakeapp')
        removed = janitor.sweep_job_documents()
        self.assertEqual(removed, 0)
        self.assertTrue(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'fakeapp.json')))
        self.assertTrue(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'fakeapp.log')))

    def test_stale_terminal_document_and_log_are_removed(self):
        stale = time.time() - (WINDOW + 60)
        self._write_doc_file('fakeapp', self._doc(phase='done',
                                                  heartbeat=stale))
        self._write_log_file('fakeapp')
        removed = janitor.sweep_job_documents()
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'fakeapp.json')))
        self.assertFalse(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'fakeapp.log')))

    def test_error_document_ages_out_the_same_way(self):
        stale = time.time() - (WINDOW + 60)
        self._write_doc_file('fakeapp', self._doc(phase='error',
                                                  heartbeat=stale))
        self.assertEqual(janitor.sweep_job_documents(), 1)

    def test_active_document_is_never_touched(self):
        doc = self._doc()  # live pid (this process) + fresh heartbeat
        self._write_doc_file('fakeapp', doc)
        self.assertEqual(janitor.sweep_job_documents(), 0)
        self.assertEqual(jobs.read_job('fakeapp.desktop'), doc)

    def test_live_pid_with_ancient_heartbeat_ages_out(self):
        # liveness needs a FRESH heartbeat: a live pid alone does not
        # make a document active — it reads as interrupted and ages out
        # under the window (rule 3), pinned here for the panel readers
        ancient = self._doc(heartbeat=time.time() - (WINDOW + 60))
        self._write_doc_file('fakeapp', ancient)
        self.assertEqual(janitor.sweep_job_documents(), 1)
        self.assertFalse(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'fakeapp.json')))

    def test_interrupted_document_survives_within_the_window(self):
        # dead pid + fresh heartbeat: reader-classified interrupted, and
        # the document stays so the panel can show it and offer a retry
        doc = self._doc(pid=_dead_pid())
        self._write_doc_file('fakeapp', doc)
        self.assertEqual(janitor.sweep_job_documents(), 0)
        self.assertEqual(jobs.read_job('fakeapp.desktop'), doc)

    def test_interrupted_document_ages_out_after_the_window(self):
        # window semantics: the clock runs from the LAST HEARTBEAT (the
        # dead job's last sign of life), not from the moment the sweep
        # first saw the document
        stale = time.time() - (WINDOW + 60)
        doc = self._doc(pid=_dead_pid(), heartbeat=stale)
        self._write_doc_file('fakeapp', doc)
        self._write_log_file('fakeapp')
        self.assertEqual(janitor.sweep_job_documents(), 1)
        self.assertFalse(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'fakeapp.json')))
        self.assertFalse(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'fakeapp.log')))

    def test_corrupt_document_survives_while_fresh(self):
        # picked rule: a corrupt document has no heartbeat, so it ages
        # out from its file mtime under the same window (pinned)
        path = self._write_doc_file('broken', None)
        self.assertEqual(janitor.sweep_job_documents(), 0)
        self.assertTrue(os.path.exists(path))

    def test_corrupt_document_ages_out_by_mtime(self):
        path = self._write_doc_file('broken', None)
        self._write_log_file('broken')
        old = time.time() - (WINDOW + 60)
        os.utime(path, (old, old))
        self.assertEqual(janitor.sweep_job_documents(), 1)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'broken.log')))

    def test_document_with_malformed_heartbeat_falls_back_to_mtime(self):
        doc = self._doc(phase='done', heartbeat='garbage')
        path = self._write_doc_file('fakeapp', doc)
        self.assertEqual(janitor.sweep_job_documents(), 0)
        old = time.time() - (WINDOW + 60)
        os.utime(path, (old, old))
        self.assertEqual(janitor.sweep_job_documents(), 1)
        self.assertFalse(os.path.exists(path))

    def test_symlinked_document_is_skipped_entirely(self):
        target = os.path.join(self.sandbox, 'outside.json')
        Path(target).write_text(json.dumps(
            self._doc(phase='done', heartbeat=time.time() - (WINDOW + 60))))
        os.makedirs(self.plugin_jobs_dir, exist_ok=True)
        link = os.path.join(self.plugin_jobs_dir, 'linked.json')
        os.symlink(target, link)
        # never followed, never removed — the writer never produces
        # symlinked documents
        self.assertEqual(janitor.sweep_job_documents(), 0)
        self.assertTrue(os.path.islink(link))
        self.assertTrue(os.path.exists(target))


class JanitorTempDirTests(_DocSeedMixin, FakeXDGTestCase):
    """sweep_update_temp_dirs: the disk-only grace-window rule."""

    def setUp(self):
        super().setUp()
        self.area = os.path.join(self.sandbox, 'tmproot')
        os.makedirs(self.area)

    def _orphan(self, name: str, age_seconds: float = None,
                child_content: bytes = None,
                child_age_seconds: float = None) -> str:
        path = os.path.join(self.area, name)
        os.makedirs(path)
        if child_content is not None:
            child = os.path.join(path, 'update.appimage')
            Path(child).write_bytes(child_content)
            if child_age_seconds is not None:
                old = time.time() - child_age_seconds
                os.utime(child, (old, old))
        if age_seconds is not None:
            old = time.time() - age_seconds
            os.utime(path, (old, old))
        return path

    def test_orphan_past_grace_is_removed(self):
        path = self._orphan('appimage-update-old',
                            age_seconds=GRACE + 300,
                            child_content=b'\x7fELFpartial',
                            child_age_seconds=GRACE + 300)
        self.assertEqual(janitor.sweep_update_temp_dirs(temp_area=self.area),
                         1)
        self.assertFalse(os.path.exists(path))

    def test_orphan_within_grace_is_kept(self):
        path = self._orphan('appimage-update-live',
                            age_seconds=GRACE // 10,
                            child_content=b'\x7fELFpartial',
                            child_age_seconds=GRACE // 10)
        janitor.sweep_update_temp_dirs(temp_area=self.area)
        self.assertTrue(os.path.isdir(path))

    def test_orphan_integrate_dir_past_grace_is_removed(self):
        # the panel kills its own --integrate URL child when it closes
        # (panel QML unload → Process destroyed → SIGTERM), which skips
        # cmd_integrate's `finally` rmtree and leaves the truncated
        # download in the temp area with no process behind it
        path = self._orphan(janitor.INTEGRATE_TEMP_PREFIX + 'an9_lb0a',
                            age_seconds=GRACE + 300,
                            child_content=b'\x7fELFpartial',
                            child_age_seconds=GRACE + 300)
        self.assertEqual(janitor.sweep_update_temp_dirs(temp_area=self.area),
                         1)
        self.assertFalse(os.path.exists(path))

    def test_live_integrate_dir_is_kept(self):
        # a running --integrate keeps writing download.appimage, so the
        # child's mtime is fresh even after a long transfer
        path = self._orphan(janitor.INTEGRATE_TEMP_PREFIX + 'live_run',
                            age_seconds=GRACE + 300,
                            child_content=b'\x7fELFpartial',
                            child_age_seconds=2.0)
        janitor.sweep_update_temp_dirs(temp_area=self.area)
        self.assertTrue(os.path.isdir(path))

    def test_integrate_prefix_is_swept(self):
        # cli.py takes the prefix from this constant, so the sweep and
        # the mkdtemp call cannot drift apart
        self.assertIn(janitor.INTEGRATE_TEMP_PREFIX,
                      janitor.UPDATE_TEMP_PREFIXES)

    def test_dir_mtime_stale_but_child_fresh_is_kept(self):
        # pins the EFFECTIVE-mtime rule: net.download_to_file keeps
        # writing one file, so a live download refreshes the file's
        # mtime while the directory's own mtime went stale at entry
        # creation — the dir must survive
        path = self._orphan('appimage-update-downloading',
                            age_seconds=GRACE + 300,
                            child_content=b'\x7fELFpartial',
                            child_age_seconds=1.0)
        janitor.sweep_update_temp_dirs(temp_area=self.area)
        self.assertTrue(os.path.isdir(path))

    def test_gearlever_prefix_is_never_touched(self):
        path = self._orphan('gearlever_appimage_ancient',
                            age_seconds=WINDOW * 10)
        self._orphan('unsquashfs-ancient', age_seconds=WINDOW * 10)
        janitor.sweep_update_temp_dirs(temp_area=self.area)
        self.assertTrue(os.path.isdir(path))
        self.assertTrue(os.path.isdir(
            os.path.join(self.area, 'unsquashfs-ancient')))

    def test_symlinked_entry_is_skipped_and_target_untouched(self):
        target = self._orphan('real-target', age_seconds=1.0)
        link = os.path.join(self.area, 'appimage-update-linked')
        os.symlink(target, link)
        janitor.sweep_update_temp_dirs(temp_area=self.area)
        self.assertTrue(os.path.islink(link))
        self.assertTrue(os.path.isdir(target))

    def test_regular_file_with_prefix_is_skipped(self):
        path = os.path.join(self.area, 'appimage-update-stray')
        Path(path).write_bytes(b'not a dir')
        old = time.time() - (GRACE + 300)
        os.utime(path, (old, old))
        janitor.sweep_update_temp_dirs(temp_area=self.area)
        self.assertTrue(os.path.isfile(path))

    def test_sweep_runs_both_surfaces_and_counts(self):
        stale = time.time() - (WINDOW + 60)
        self._write_doc_file('fakeapp', self._doc(phase='done',
                                                  heartbeat=stale))
        self._write_log_file('fakeapp')
        self._orphan('appimage-update-old', age_seconds=GRACE + 300)
        counts = janitor.sweep(temp_area=self.area)
        self.assertEqual(counts, {'documents_removed': 1,
                                  'temp_dirs_removed': 1,
                                  'icons_removed': 0})
        self.assertFalse(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'fakeapp.json')))
        self.assertFalse(os.path.exists(
            os.path.join(self.area, 'appimage-update-old')))


class JanitorHookTests(_DocSeedMixin, InProcessCliMixin, FakeXDGTestCase):
    """The two production hooks, through the in-process cmd_* seam."""

    def _seed_stale_terminal(self, stem='staleapp'):
        stale = time.time() - (WINDOW + 60)
        self._write_doc_file(stem, self._doc(phase='done',
                                             heartbeat=stale))
        self._write_log_file(stem)
        return (os.path.join(self.plugin_jobs_dir, stem + '.json'),
                os.path.join(self.plugin_jobs_dir, stem + '.log'))

    def test_list_installed_removes_stale_documents(self):
        doc_path, log_path = self._seed_stale_terminal()
        # the temp-dir half is patched out: hook tests stay hermetic
        with mock.patch.object(janitor, 'sweep_update_temp_dirs',
                               return_value=0) as temp_sweep:
            out, err, code = self.run_cmd(cmd_list_installed, ['--json'])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['installed'], [])
        temp_sweep.assert_called_once()
        self.assertFalse(os.path.exists(doc_path))
        self.assertFalse(os.path.exists(log_path))

    def test_list_installed_leaves_fresh_and_active_documents(self):
        self._write_doc_file('freshapp', self._doc(
            phase='done', heartbeat=time.time() - 60))
        active = self._doc()  # live pid + fresh heartbeat
        self._write_doc_file('activeapp', active)
        with mock.patch.object(janitor, 'sweep_update_temp_dirs',
                               return_value=0):
            out, err, code = self.run_cmd(cmd_list_installed, ['--json'])
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.exists(
            os.path.join(self.plugin_jobs_dir, 'freshapp.json')))
        self.assertEqual(jobs.read_job('activeapp.desktop'), active)

    def test_job_start_in_the_parent_sweeps_before_spawning(self):
        self.install_fake_app()
        doc_path, log_path = self._seed_stale_terminal('staleapp')
        with mock.patch.object(janitor, 'sweep_update_temp_dirs',
                               return_value=0), \
                mock.patch.object(jobs_commands, '_spawn_update_job',
                                  return_value=(4242, '/j.json', '/j.log')):
            out, err, code = self.run_cmd(
                cmd_update, ['fakeapp', '--yes', '--json', '--async'])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['result'], 'job-started')
        self.assertFalse(os.path.exists(doc_path))
        self.assertFalse(os.path.exists(log_path))

    def test_job_start_refusal_keeps_active_document(self):
        self.install_fake_app()
        active = self._doc()
        self._write_doc_file('fakeapp', active)
        with mock.patch.object(janitor, 'sweep_update_temp_dirs',
                               return_value=0):
            out, err, code = self.run_cmd(
                cmd_update, ['fakeapp', '--yes', '--json', '--async'])
        self.assertEqual(code, 1)
        self.assertIn('already active', json.loads(out)['error'])
        self.assertEqual(jobs.read_job('fakeapp.desktop'), active)


class SweepThrottleTests(_DocSeedMixin, InProcessCliMixin, FakeXDGTestCase):
    """--list-installed runs on the panel's 10 s poll, and a sweep is an
    unbounded os.listdir + stat walk of the shared temp dir in the CLI's
    FOREGROUND — so the listing hook is throttled to one sweep per
    janitor.SWEEP_THROTTLE_SECONDS through a marker file in the plugin
    state dir (never /tmp). A job start still sweeps unconditionally."""

    def test_first_call_sweeps(self):
        with mock.patch.object(janitor, 'sweep') as sweep:
            swept = janitor.sweep_throttled()
        self.assertTrue(swept)
        sweep.assert_called_once()

    def test_second_call_inside_the_window_is_throttled(self):
        with mock.patch.object(janitor, 'sweep') as sweep:
            self.assertTrue(janitor.sweep_throttled(now=1000.0))
            self.assertFalse(janitor.sweep_throttled(now=1000.0 + 60))
        self.assertEqual(sweep.call_count, 1)

    def test_call_after_the_window_sweeps_again(self):
        start = 1000.0
        with mock.patch.object(janitor, 'sweep') as sweep:
            self.assertTrue(janitor.sweep_throttled(now=start))
            self.assertTrue(janitor.sweep_throttled(
                now=start + janitor.SWEEP_THROTTLE_SECONDS + 1))
        self.assertEqual(sweep.call_count, 2)

    def test_missing_marker_sweeps(self):
        # the marker is an optimisation, never a precondition: a fresh
        # sandbox (or a marker removed by hand) must still sweep
        self.assertFalse(os.path.exists(janitor.sweep_marker_path()))
        with mock.patch.object(janitor, 'sweep') as sweep:
            self.assertTrue(janitor.sweep_throttled())
        sweep.assert_called_once()

    def test_corrupt_marker_sweeps(self):
        Path(janitor.sweep_marker_path()).parent.mkdir(
            parents=True, exist_ok=True)
        Path(janitor.sweep_marker_path()).write_text('not-a-timestamp')
        with mock.patch.object(janitor, 'sweep') as sweep:
            self.assertTrue(janitor.sweep_throttled())
        sweep.assert_called_once()
        # …and the sweep re-stamped it (new JSON format), so the marker
        # is healthy again
        stamp = json.loads(Path(janitor.sweep_marker_path()).read_text())
        self.assertEqual(stamp['v'], icon.SANITIZER_VERSION)
        self.assertLessEqual(abs(stamp['at'] - time.time()), 60)

    def test_marker_lives_in_the_plugin_state_dir(self):
        # never bare in the temp area: the marker must sit inside the
        # plugin's own state dir (namespaced, and not a name the sweep's
        # temp cleanup could ever be asked to remove)
        self.assertEqual(os.path.dirname(janitor.sweep_marker_path()),
                         os.path.dirname(self.plugin_jobs_dir))
        self.assertNotEqual(os.path.dirname(janitor.sweep_marker_path()),
                            os.path.realpath(tempfile.gettempdir()))

    def _stamp(self, v=None, at=None):
        path = janitor.sweep_marker_path()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({
            'v': icon.SANITIZER_VERSION if v is None else v,
            'at': time.time() if at is None else at}))
        return path

    def test_marker_json_carries_the_sanitiser_version(self):
        self._stamp()
        stamp = json.loads(Path(janitor.sweep_marker_path()).read_text())
        self.assertEqual(stamp['v'], icon.SANITIZER_VERSION)
        self.assertIsInstance(stamp['at'], float)

    def test_marker_is_stamped_only_after_the_sweep(self):
        # the reviewer-demanded ordering: an interrupted sweep must leave
        # the OLD marker behind, so the next poll re-sweeps — a marker
        # stamped BEFORE the sweep would make a half-finished pass look
        # complete for a whole throttle window
        observed = {}

        def spy(now=None, temp_area=None, icons_dir=None):
            observed['at_sweep'] = os.path.exists(
                janitor.sweep_marker_path())
            return {'documents_removed': 0, 'temp_dirs_removed': 0,
                    'icons_removed': 0}

        with mock.patch.object(janitor, 'sweep', side_effect=spy):
            self.assertTrue(janitor.sweep_throttled())
        self.assertFalse(observed['at_sweep'])
        self.assertTrue(os.path.exists(janitor.sweep_marker_path()))

    def test_legacy_bare_float_marker_sweeps_once_and_is_upgraded(self):
        path = janitor.sweep_marker_path()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(repr(time.time() - 1.0))
        with mock.patch.object(janitor, 'sweep') as sweep:
            self.assertTrue(janitor.sweep_throttled())
        sweep.assert_called_once()
        stamp = json.loads(Path(path).read_text())
        self.assertEqual(stamp['v'], icon.SANITIZER_VERSION)
        # …and the upgraded marker throttles the next poll again
        with mock.patch.object(janitor, 'sweep') as sweep:
            self.assertFalse(janitor.sweep_throttled())
        sweep.assert_not_called()

    def test_marker_type_laxities_never_throttle(self):
        # strictness is fail-safe: a wrong-typed v or a non-finite at
        # reads as "no marker" and costs one sweep, never a skip
        for doc in (
                {'v': 2.0, 'at': time.time()},        # float version
                {'v': True, 'at': time.time()},       # bool version
                {'v': '2', 'at': time.time()},        # string version
                {'v': icon.SANITIZER_VERSION,
                 'at': str(time.time())},             # string stamp
                {'v': icon.SANITIZER_VERSION, 'at': True},
                {'v': icon.SANITIZER_VERSION, 'at': None},
                {'at': time.time()},                  # v missing
        ):
            Path(janitor.sweep_marker_path()).parent.mkdir(
                parents=True, exist_ok=True)
            Path(janitor.sweep_marker_path()).write_text(json.dumps(doc))
            with mock.patch.object(janitor, 'sweep') as sweep, \
                    self.subTest(doc=doc):
                self.assertTrue(janitor.sweep_throttled())
                sweep.assert_called_once()

    def test_exact_int_version_with_finite_stamp_throttles(self):
        self._stamp(v=int(icon.SANITIZER_VERSION))
        with mock.patch.object(janitor, 'sweep') as sweep:
            self.assertFalse(janitor.sweep_throttled())
        sweep.assert_not_called()

    def test_marker_from_an_older_gate_version_sweeps_again(self):
        self._stamp(v=icon.SANITIZER_VERSION - 1)
        with mock.patch.object(janitor, 'sweep') as sweep:
            self.assertTrue(janitor.sweep_throttled())
        sweep.assert_called_once()

    def test_list_installed_sweeps_only_once_per_window(self):
        with mock.patch.object(janitor, 'sweep') as sweep:
            for _ in range(3):
                out, err, code = self.run_cmd(
                    cmd_list_installed, ['--json'])
                self.assertEqual(code, 0, err)
        self.assertEqual(sweep.call_count, 1)

    def test_job_start_sweeps_unconditionally(self):
        # a fresh marker (the panel just listed) must not stop a job start
        # from sweeping: that hook is not throttled
        self.install_fake_app()
        janitor.sweep_throttled()
        with mock.patch.object(janitor, 'sweep') as sweep, \
                mock.patch.object(jobs_commands, '_spawn_update_job',
                                  return_value=(4242, '/j.json', '/j.log')):
            out, err, code = self.run_cmd(
                cmd_update, ['fakeapp', '--yes', '--json', '--async'])
        self.assertEqual(code, 0, err)
        sweep.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()


class IconSweepTests(FakeXDGTestCase):
    """The on-disk backstop for icons installed before the sanitiser.

    sanitize_icon() runs at extract time only, so a `.icons/<stem>.png`
    written by an older plugin version is otherwise decoded by Panel.qml
    on every panel open with no bound at all. The sweep therefore runs the
    FULL sanitiser over the retained icons: what the sanitiser rewrites is
    rewritten, what it refuses is removed. The header-only backstop it
    replaced could only read the IHDR, so a small-dimension icon full of
    inflated metadata passed it and was decoded unbounded.

    FakeXDGTestCase is NOT optional here: sweep_icons loads and persists
    the sanitisation registry through the plugin state dir, and this
    class's first version (plain unittest.TestCase) wrote the real user
    state dir on every run (issue found in review round 3).
    """

    def setUp(self):
        super().setUp()
        self.icons = tempfile.mkdtemp(prefix='icons-sweep-')
        self.addCleanup(shutil.rmtree, self.icons, True)

    def _write(self, name, data):
        path = os.path.join(self.icons, name)
        with open(path, 'wb') as handle:
            handle.write(data)
        return path

    def _read(self, path):
        with open(path, 'rb') as handle:
            return handle.read()

    def _hostile_svg(self):
        return (b'<svg xmlns="http://www.w3.org/2000/svg" '
                b'xmlns:xlink="http://www.w3.org/1999/xlink" '
                b'width="16" height="16">'
                b'<image width="16" height="16" '
                b'xlink:href="data:image/png;base64,AAAA"/></svg>')

    def _png_with_metadata(self):
        # a small frame whose metadata chunk inflates to a megabyte: the
        # amplification a header-only check cannot see
        bomb = zlib.compress(b'A' * (1024 * 1024), 9)
        return build_png(8, 8, extra=[(b'zTXt', b'Comment\x00\x00' + bomb)])

    def test_retained_png_with_metadata_is_rewritten(self):
        path = self._write('retained.png', self._png_with_metadata())

        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 0)

        self.assertTrue(os.path.exists(path))
        rewritten = self._read(path)
        self.assertNotIn(b'zTXt', rewritten)
        self.assertEqual(chunk_types(rewritten), [b'IHDR', b'IDAT', b'IEND'])
        # the rewritten file is still a PNG the sanitiser accepts
        self.assertTrue(rewritten.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(icon.sanitize_icon(rewritten, 'image/png'),
                         rewritten)

    def test_retained_hostile_svg_is_removed(self):
        path = self._write('hostile.svg', self._hostile_svg())

        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 1)

        self.assertFalse(os.path.exists(path))

    def test_oversized_icon_is_removed(self):
        # past the extractor's stored-byte cap: not worth sanitising
        path = self._write('big.png',
                           b'\x00' * (extractor.MAX_ICON_BYTES + 1))

        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 1)

        self.assertFalse(os.path.exists(path))

    def test_oversized_svg_is_removed(self):
        big = self._write('big.svg',
                          b'<svg>' + b' ' * (icon.MAX_SVG_BYTES + 1))
        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 1)
        self.assertFalse(os.path.exists(big))

    def test_symlink_is_never_followed_or_removed(self):
        outside = tempfile.mkdtemp(prefix='icons-outside-')
        self.addCleanup(shutil.rmtree, outside, True)
        target = os.path.join(outside, 'target.png')
        with open(target, 'wb') as handle:
            handle.write(b'not an icon')
        link = os.path.join(self.icons, 'link.png')
        os.symlink(target, link)

        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 0)

        self.assertTrue(os.path.islink(link))
        # the target is outside the folder: it is neither read nor removed
        self.assertEqual(self._read(target), b'not an icon')

    def test_garbage_file_is_removed_and_the_sweep_survives(self):
        junk = self._write('junk.png', b'not an icon at all')
        fifo = os.path.join(self.icons, 'pipe.png')
        os.mkfifo(fifo)

        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 1)

        self.assertFalse(os.path.exists(junk))
        self.assertTrue(os.path.exists(fifo))

    @unittest.skipIf(os.geteuid() == 0, 'root reads every file')
    def test_unreadable_icon_is_removed_and_the_sweep_survives(self):
        path = self._write('secret.png', build_png(8, 8))
        os.chmod(path, 0o000)
        self.addCleanup(
            lambda: os.path.exists(path) and os.chmod(path, 0o644))

        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 1)

        self.assertFalse(os.path.exists(path))

    def test_already_sanitised_icon_is_left_unchanged(self):
        data = build_png(8, 8)
        path = self._write('clean.png', data)
        before = os.stat(path)

        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 0)

        after = os.stat(path)
        self.assertEqual(self._read(path), data)
        # the same inode and the same mtime: the file was not rewritten
        self.assertEqual(after.st_ino, before.st_ino)
        self.assertEqual(after.st_mtime_ns, before.st_mtime_ns)

    def test_valid_svg_survives_unchanged(self):
        svg = (b'<svg xmlns="http://www.w3.org/2000/svg" width="16" '
               b'height="16"><rect width="16" height="16"/></svg>')
        path = self._write('ok.svg', svg)
        before = os.stat(path)

        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 0)

        self.assertEqual(self._read(path), svg)
        self.assertEqual(os.stat(path).st_ino, before.st_ino)

    def test_extensionless_png_is_detected_by_its_content(self):
        path = self._write('noext', self._png_with_metadata())

        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 0)

        self.assertNotIn(b'zTXt', self._read(path))

    def test_unknown_file_type_is_removed(self):
        # nothing decodes it, and the sanitiser has no format to work
        # with: it cannot be made safe, so it goes
        other = self._write('notes.txt', b'x' * 4096)
        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons), 1)
        self.assertFalse(os.path.exists(other))

    def test_missing_directory_is_a_no_op(self):
        self.assertEqual(janitor.sweep_icons(
            icons_dir=os.path.join(self.icons, 'absent')), 0)
        self.assertEqual(janitor.sweep_icons(icons_dir=None), 0)


class IconRegistrySweepTests(FakeXDGTestCase):
    """sweep_icons mirrors every per-icon outcome into the sanitisation
    registry the listing's verdict reads: kept/rewritten icons get an
    entry recording the CURRENT stat, removed/skipped ones lose theirs,
    stale entries are pruned, and a changed map is persisted. The
    registry path resolves inside the FakeXDGTestCase sandbox — never
    the real user state dir."""

    def setUp(self):
        super().setUp()
        self.icons = tempfile.mkdtemp(prefix='icons-reg-')
        self.addCleanup(shutil.rmtree, self.icons, True)
        self.registry = icon.sanitized_registry_path()

    def _write(self, name, data):
        path = os.path.join(self.icons, name)
        with open(path, 'wb') as handle:
            handle.write(data)
        return path

    def _entry(self, path):
        st = os.lstat(path)
        return {'v': icon.SANITIZER_VERSION, 's': st.st_size,
                'm': st.st_mtime_ns}

    def test_sweep_records_kept_and_rewritten_and_drops_the_rest(self):
        clean = self._write('clean.png', build_png(8, 8))
        bomb = zlib.compress(b'A' * (1024 * 1024), 9)
        dirty = self._write('dirty.png',
                            build_png(8, 8, extra=[(b'zTXt', b'C\x00\x00'
                                                   + bomb)]))
        hostile = self._write('hostile.svg',
                              b'<svg xmlns="http://www.w3.org/2000/svg" '
                              b'width="16" height="16"><image/></svg>')
        outside = self._write('target.png', b'x')
        link = os.path.join(self.icons, 'link.png')
        os.unlink(outside)
        os.symlink(os.path.join(self.icons, 'absent.png'), link)

        reg = {}
        self.assertEqual(janitor.sweep_icons(icons_dir=self.icons, reg=reg),
                         1)  # only the hostile svg is removed

        self.assertEqual(reg[clean], self._entry(clean))
        self.assertEqual(reg[dirty], self._entry(dirty))
        self.assertNotIn(hostile, reg)
        self.assertNotIn(link, reg)
        # the changed map was persisted
        self.assertEqual(icon.load_sanitized_registry(),
                         {clean: reg[clean], dirty: reg[dirty]})

    def test_sweep_prunes_entries_for_gone_icons(self):
        stale = os.path.join(self.icons, 'uninstalled.png')
        reg = {stale: {'v': icon.SANITIZER_VERSION, 's': 1, 'm': 1},
               '/elsewhere/kept.png': {'v': icon.SANITIZER_VERSION,
                                       's': 1, 'm': 1}}
        janitor.sweep_icons(icons_dir=self.icons, reg=reg)
        self.assertNotIn(stale, reg)
        self.assertIn('/elsewhere/kept.png', reg)

    def test_sweep_without_changes_does_not_touch_the_registry_file(self):
        clean = self._write('clean.png', build_png(8, 8))
        icon.save_sanitized_registry({clean: self._entry(clean)})
        before = Path(self.registry).read_bytes()
        reg = icon.load_sanitized_registry()
        janitor.sweep_icons(icons_dir=self.icons, reg=reg)
        self.assertEqual(Path(self.registry).read_bytes(), before)


class SandboxIsolationPinTests(FakeXDGTestCase):
    """P1 regression pin (review round 3): the registry and the throttle
    marker must resolve UNDER the sandboxed $XDG_STATE_HOME while a
    FakeXDGTestCase runs — a prefix assertion, so the pin survives the
    path layout inside the state dir. The first version of the icon
    sweep tests (plain unittest.TestCase) wrote the real user state dir
    (`sanitized-icons.json`, `last-sweep`) on every suite run."""

    def test_registry_and_marker_resolve_under_the_sandbox(self):
        # the sandbox itself must not BE the real user state dir, or the
        # prefix assertion below would prove nothing
        self.assertNotEqual(
            self.state_home,
            os.path.join(os.path.expanduser('~'), '.local', 'state'))
        for path in (icon.sanitized_registry_path(),
                     janitor.sweep_marker_path()):
            with self.subTest(path=path):
                self.assertTrue(path.startswith(
                    self.state_home + os.sep), path)
