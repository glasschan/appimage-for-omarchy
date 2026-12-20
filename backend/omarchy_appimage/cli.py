# cli.py — the CLI facade: usage text, verb dispatch table and main.
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
#
# Every verb lives in commands/ (one concern per module): envelope helpers,
# integrate/preview, listing/removal, update checks, the update pipeline,
# the async job runner and the settings verbs. This module is only the
# dispatch surface: USAGE, COMMANDS and main(). Production code calls its
# collaborators from their defining modules; callers patch those modules.
#
# Derived from GearLever (c) mijorus, GPL-3.0.
#
# Contract: with --json, stdout carries ONLY the JSON document; every
# human-readable line and all logging goes to stderr (PRD §8).

import logging
import os
import sys

from . import constants, net
from .commands import (checks, exec_scale, integrate, launches, listing,
                       settings, update)
from .commands.envelope import (EXIT_ERROR, EXIT_OK, EXIT_USAGE,
                                OperationError, UsageError, _print_json)
from .provider import InternalError


USAGE = f"""Usage: python3 main.py [OPTION...]

Manage AppImages (integrate / list / update / remove) for {constants.APP_NAME}.

Commands:
  --integrate <path|url> Integrate an AppImage (extracts .desktop and
                           icon, moves the file into the managed folder).
                           A URL is downloaded and, when possible, its
                           publisher digest is verified: a GitHub release
                           download URL (github.com/<o>/<r>/releases/
                           download/<tag>/<f>) requires the asset's sha256
                           digest; a .zsync URL is checked against the
                           control file's SHA-1. GitLab / Codeberg /
                           Forgejo release URLs and plain https URLs are
                           installed with reduced assurance (AppImage
                           magic + advertised size) and wired to the
                           matching update source
  --preview-integrate <p> Show what --integrate would install (source
                           kind, app name/version, destination, how the
                           artifact will be verified) without installing,
                           downloading or executing anything — an
                           offline, advisory preview document
  --list-installed         List integrated apps
  --repair-entries         Repair clobbered plugin-owned desktop entries
                           and entry points that point at a moved plugin
                           directory; read-only unless run explicitly
  --remove <target>        Trash an AppImage, its .desktop file and its
                           icon; <target> may be the AppImage path, the
                           desktop id (e.g. neovim.desktop) or the app name
                           (a stale record whose .desktop file is gone is
                           removed by its desktop id too)
  --undo-remove <target>   Restore the last removed app from the Trash,
                           including its apps.ini configuration; <target>
                           must match that removal's desktop id or
                           AppImage path
  --list-updates           Check every installed app that has an update
                           source for a new release
  --update <target>        Download and install an update (--keep-both
                           keeps the old version, --force updates even
                           while the app is running, --kill-running closes
                           the running app first, --async runs the
                           whole update as a detached background job and
                           reports `job-started` immediately; the job's
                           progress is published as a JSON document
                           under $XDG_STATE_HOME)
  --set-update-source ...  Set a custom update source:
                           <target> --manager <name> [key=value ...]
                           (--unset removes it again)
  --get-update-source ...  Show the configured update source of <target>
                           (--json carries the manager and its config)
  --list-update-managers   List the available update managers and the
                           config keys each one accepts
  --fetch-updates          One-shot background update check; sends a
                           desktop notification when something is new
                           (used by the panel's timer service)
  --scan-launched          List running local AppImages that are not
                           integrated and not dismissed
  --dismiss-launch <path>  Dismiss the running AppImage at <path> from
                           --scan-launched until the file changes
  --pick-file              Open a native single-file, AppImage-filtered
                           file dialog in a child process (desktop portal
                           first, zenity fallback) and print the picked
                           path. A crashed or stuck dialog yields a typed
                           error, never a hang; with no dialog backend
                           available the result is "unavailable" and the
                           panel keeps the path field
  --exec-with-scale <i>    Launch the AppImage at <i> with GDK_SCALE set
                           to the focused monitor's scale factor (a
                           bounded, best-effort compositor query: when
                           it cannot answer, the child inherits the
                           caller's environment unchanged). The image's
                           arguments follow the path verbatim and never
                           pass through a shell; the process is replaced
                           by os.execve, so no wrapper outlives the app
  --settings               Show the current settings
  --set-setting <k>=<v>    Change one setting (e.g.
                           --set-setting update_check_enabled=false)

Options:
  --json                   Machine-readable JSON on stdout (requires --yes
                           for --integrate/--remove/--update)
  --yes | -y               Skip any interactive question
  --replace                On integrate name conflict, replace the already
                           integrated app instead of keeping both
  --keep-both              On --update, install the new version next to
                           the old one instead of replacing it
  --force                  On --update, proceed even while the app runs
  --kill-running           On --update, close the running app first (asks
                           on a terminal) and then update
  --delete                 Delete files permanently instead of trashing
  --help | -h              Show this help

Exit codes:
  0  success
  1  operation error (not installed, extraction failed, ...)
  2  usage error (unknown option, missing argument, ...)

Managed folder: {constants.DEFAULT_APPIMAGES_FOLDER} (configurable via
{os.path.relpath(constants.settings_path(), constants.xdg_config_home())}).
XDG_DATA_HOME / XDG_CONFIG_HOME are honoured."""


# -------------------------------------------------------------------- entry

COMMANDS = {
    'integrate': integrate.cmd_integrate,
    'preview-integrate': integrate.cmd_preview_integrate,
    'list-installed': listing.cmd_list_installed,
    'repair-entries': listing.cmd_repair_entries,
    'remove': listing.cmd_remove,
    'undo-remove': listing.cmd_undo_remove,
    'list-updates': checks.cmd_list_updates,
    'update': update.cmd_update,
    'set-update-source': settings.cmd_set_update_source,
    'get-update-source': settings.cmd_get_update_source,
    'list-update-managers': settings.cmd_list_update_managers,
    'fetch-updates': checks.cmd_fetch_updates,
    'scan-launched': launches.cmd_scan_launched,
    'dismiss-launch': launches.cmd_dismiss_launch,
    'pick-file': settings.cmd_pick_file,
    'exec-with-scale': exec_scale.cmd_exec_with_scale,
    'settings': settings.cmd_settings,
    'set-setting': settings.cmd_set_setting,
}



def _intercept_scope(args: list) -> list:
    """The tokens the global intercepts (`--help`, `--json`) may look at.

    For the `--exec-with-scale` verb only the first token is ours — the
    image path — and everything after it belongs to the APP (the launch
    contract). An app argument like `--help` or `--json` must never be
    eaten by a plugin-level intercept, so for that verb the intercepts
    see only the tokens before the image path (which can carry neither).
    """
    if args and args[0].lstrip('-') == 'exec-with-scale':
        return args[:1]
    return args


def main(argv: list) -> int:
    args = argv[1:]

    if not args or args[0] in ('--help', '-h'):
        print(USAGE)
        return EXIT_OK if args else EXIT_USAGE

    command = COMMANDS.get(args[0].lstrip('-'))
    if command is None:
        print(f'Error: unknown option {args[0]!r}\n', file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return EXIT_USAGE

    scoped = _intercept_scope(args)
    if '--help' in scoped[1:]:
        print(USAGE)
        return EXIT_OK

    try:
        return command(args[1:])
    except UsageError as e:
        print(f'Error: {e}', file=sys.stderr)
        print(USAGE, file=sys.stderr)
        if '--json' in scoped:
            # usage errors keep the same error-document shape as any
            # other failure in --json mode
            _print_json({
                'schema_version': constants.JSON_SCHEMA_VERSION,
                'result': 'error',
                'error': str(e),
            })
        return EXIT_USAGE
    except (OperationError, InternalError, FileNotFoundError,
            net.NetworkError) as e:
        message = e.message if isinstance(e, InternalError) else str(e)
        print(f'Error: {message}', file=sys.stderr)
        if '--json' in scoped:
            # in --json mode the caller expects a machine-readable error
            # document on stdout as well (QML shows it in the panel)
            _print_json({
                'schema_version': constants.JSON_SCHEMA_VERSION,
                'result': 'error',
                'error': message,
            })
        return EXIT_ERROR
    except Exception as e:
        logging.exception('unexpected error')
        print(f'Error: {e}', file=sys.stderr)
        if '--json' in scoped:
            _print_json({
                'schema_version': constants.JSON_SCHEMA_VERSION,
                'result': 'error',
                'error': str(e),
            })
        return EXIT_ERROR
