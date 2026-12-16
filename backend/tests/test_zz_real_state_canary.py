# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
# test_zz_real_state_canary.py — deterministic suite state-isolation checks.
#
# The previous version snapshotted the REAL user state directory at import
# and failed if any byte changed by the time this module ran. That was
# order-dependent and raced the live panel's throttled sweep, producing
# flakes that had nothing to do with the test suite. These checks replace
# it with explicit assertions that the sandbox and its child-process
# environment never resolve to the live state dir in the first place.

import os
import unittest

from helpers import FakeXDGTestCase

from omarchy_appimage import constants, icon, janitor, jobs


class RealStateIsolationTests(FakeXDGTestCase):
    """Every state path resolves inside this test's sandbox, and a real
    write through the production resolver lands there too — never in the
    user's live $XDG_STATE_HOME."""

    def test_state_resolvers_resolve_inside_the_sandbox(self):
        for path in (constants.plugin_state_dir(),
                     icon.sanitized_registry_path(),
                     janitor.sweep_marker_path(),
                     jobs.job_document_path('example.desktop')):
            with self.subTest(path=path):
                self.assertTrue(path.startswith(self.state_home + os.sep),
                                path)

    def test_registry_write_lands_in_the_sandbox(self):
        icon.save_sanitized_registry({})
        registry = icon.sanitized_registry_path()
        self.assertTrue(registry.startswith(self.state_home + os.sep))
        self.assertTrue(os.path.isfile(registry))

    def test_cli_subprocess_environment_is_fully_sandboxed(self):
        env = self.cli_env({'EXTRA': '1'})
        self.assertEqual(env['HOME'], self.home)
        self.assertEqual(env['XDG_DATA_HOME'], self.data_home)
        self.assertEqual(env['XDG_CONFIG_HOME'], self.config_home)
        self.assertEqual(env['XDG_STATE_HOME'], self.state_home)
        self.assertEqual(env['XDG_CACHE_HOME'], self.cache_home)
        self.assertEqual(env['XDG_RUNTIME_DIR'], self.runtime_dir)
        self.assertEqual(env['EXTRA'], '1')
        # overrides win without mutating the sandbox map
        override = self.cli_env({'XDG_STATE_HOME': self.sandbox})
        self.assertEqual(override['XDG_STATE_HOME'], self.sandbox)
        self.assertEqual(self._isolated_env['XDG_STATE_HOME'],
                         self.state_home)


if __name__ == '__main__':
    unittest.main()
