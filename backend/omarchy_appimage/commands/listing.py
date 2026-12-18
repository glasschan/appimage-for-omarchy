# listing.py — the --list-installed, --repair-entries and --remove verbs.
#
# The listing is the panel's 10 s poll: one janitor sweep (throttled), ONE
# process probe for the whole table, the pending-verdict record read once.
# --remove refuses while that app's update job is live (document or claim)
# and trashes (or deletes) the file, its .desktop entry and its icon.
#
# Derived from GearLever (c) mijorus, GPL-3.0.

import logging
import os
import sys

from .. import constants, janitor, jobs, procs, settings, icon, removal_undo
from ..ini_config import Config
from ..provider_types import AppImageListElement, InstalledStatus
from ..updaters import UpdateManagerChecker
from .jobs import _job_desktop_id
from .envelope import (EXIT_ERROR, EXIT_OK, EXIT_USAGE, OperationError,
                       UsageError, _ask, _make_app_json, _print_json,
                       _print_table, _reject_unknown_options,
                       _remove_flag_value, _resolve_target, _runtime_block,
                       _updates_state_key, appimage_provider)


def cmd_list_installed(args: list) -> int:
    _reject_unknown_options(args, {'--json'})
    json_output = '--json' in args
    # janitor sweep: fossils (terminal/interrupted job documents past the
    # acknowledgement window and orphan update temp dirs past the grace
    # window) go away on every listing. THROTTLED: the panel polls this
    # every 10 s and each sweep is an unbounded listdir + stat walk of the
    # shared temp dir in this process's foreground (the job-start hook stays
    # unthrottled). Best-effort by contract: never raises. The icon sweep
    # is handed the managed folder's .icons.
    janitor.sweep_throttled(
        icons_dir=os.path.join(settings.appimages_folder(), '.icons'))
    apps = appimage_provider.list_installed()
    # ONE process table + one mounts read for the whole listing: the panel
    # polls this every 10 s, so the cost must not grow with the number of
    # installed apps. Every running answer and process count below reads
    # through this one scan.
    scan = procs._cached_probe()

    if json_output:
        # The remembered verdict of the last check: read ONCE for the
        # whole listing and matched per app by the record's own key.
        state = settings.load_updates_state()
        # The icon display gate: the registry is read ONCE and persisted
        # ONCE after the loop, and only when the loop actually changed it,
        # so a clean 10 s poll costs no registry write.
        reg = icon.load_sanitized_registry()
        dirty = []
        table = []
        for a in apps:
            # check_url_for_app is local-only (apps.ini config + the
            # embedded .upd_info ELF section) and fills the manager /
            # embedded_source fields; available_version / download_size
            # stay null until an actual check runs.
            icon_base = _listing_icon_base(a)
            verdicts = _listing_icon_verdicts(a, reg, dirty, base=icon_base)
            app_json = _make_app_json(
                a, manager=UpdateManagerChecker.check_url_for_app(a),
                probe=scan, pending=state.get(_updates_state_key(a)),
                icon_safe=verdicts)
            # Additive: only advertise the exact base whose candidates were
            # verified above. The shell loads this base, never a separately
            # derived directory the gate did not prove.
            app_json['icon_base'] = (
                icon_base if (icon_base and verdicts) else None)
            table.append(app_json)
        if dirty:
            icon.save_sanitized_registry(reg)
        _print_json({
            'schema_version': constants.JSON_SCHEMA_VERSION,
            'installed': table,
            # additive envelope key (schema_version stays 1): best-effort
            # runtime capability states for the panel's launch-failure
            # banner; probing never errors the call
            'runtime': _runtime_block(),
        })
        return EXIT_OK

    if not apps:
        print('No AppImages integrated yet')
        return EXIT_OK

    rows = []
    for a in apps:
        running = ' (running)' if appimage_provider.is_app_running(a, probe=scan) else ''
        rows.append([a.name + running,
                     a.version or 'Not specified',
                     a.file_path])

    _print_table(rows)
    return EXIT_OK


def cmd_repair_entries(args: list) -> int:
    """Explicit repair pass for clobbered desktop entries and entry points
    left behind by a moved plugin directory. Only plugin-owned (apps.ini)
    records are touched; read-only --list-installed stays side-effect free.
    Repairs run under the plugin-wide install lock inside the provider."""
    _reject_unknown_options(args, {'--json'})
    json_output = '--json' in args

    report = appimage_provider.repair_entries_report()
    repaired = sorted(report.get('repaired') or [])

    if json_output:
        _print_json({
            'schema_version': constants.JSON_SCHEMA_VERSION,
            'result': 'ok',
            'repaired': repaired,
        })
        return EXIT_OK

    if not repaired:
        print('No desktop entries needed repair')
        return EXIT_OK
    print(f'Repaired {len(repaired)} desktop entr'
          f'{"y" if len(repaired) == 1 else "ies"}:')
    for desktop_path in repaired:
        print(f'  {desktop_path}')
    return EXIT_OK


def cmd_remove(args: list) -> int:
    _reject_unknown_options(args, {'--json', '--yes', '-y', '--delete'})
    json_output = '--json' in args
    assume_yes = ('-y' in args) or ('--yes' in args)
    force = '--delete' in args

    if json_output and not assume_yes:
        _print_json({
            'schema_version': constants.JSON_SCHEMA_VERSION,
            'result': 'error',
            'error': '--json mode requires --yes (no interactive prompts)',
        })
        return EXIT_USAGE

    positional = _remove_flag_value(args, ['--json', '--yes', '-y',
                                           '--delete'])
    if not positional:
        raise UsageError('missing argument: --remove <name-or-desktop-id>')

    el = _resolve_target(positional[0])

    # Removal during that app's update job is refused here, by the module
    # that owns the job, not only by the panel's button. A job that cannot
    # name a document cannot exist for this app.
    try:
        job_id = _job_desktop_id(el)
    except OperationError:
        job_id = ''
    if job_id:
        active = jobs.active_job(job_id)
        if active is not None:
            raise OperationError(
                f'{el.file_path} is being updated by a running job '
                f'(pid {active.get("pid")}); refusing to remove it')
        # A synchronous --update writes no job document, so the document
        # check alone would let this command uninstall the file it is
        # replacing; ask the claim itself.
        if jobs.claim_held(job_id):
            raise OperationError(
                f'{el.file_path} is being updated right now; refusing to '
                'remove it')

    q = 'Do you really want to delete this AppImage?'
    if force:
        q += ' This action is irreversible'

    if not assume_yes:
        ans = _ask(f'{q} (y/N)', ['y', 'Y', 'n', 'N'])
        if ans.lower() != 'y':
            return EXIT_OK

    config_snapshot = Config.snapshot_app_config(el)
    desktop_file_path = ((el.desktop_entry.getFileName()
                          if el.desktop_entry else None)
                         or el.desktop_file_path
                         or '')
    if not desktop_file_path:
        desktop_file_path = Config.get_app_config(el).get(
            'desktop_file_path', '') or ''
    desktop_id = (os.path.basename(desktop_file_path)
                  if desktop_file_path else '')

    removal = appimage_provider.uninstall(el, force_delete=force)
    if not isinstance(removal, dict):
        removal = {}
    removed = removal.get('removed') or []
    errors = removal.get('errors') or []
    surviving = removal.get('surviving') or []

    if errors or surviving:
        surviving_paths = [p for p in surviving if p]
        for entry in errors:
            path = entry.get('path') if isinstance(entry, dict) else None
            if path and path not in surviving_paths:
                surviving_paths.append(path)
        detail = '; '.join(
            f"{entry.get('path', '')}: {entry.get('error', '')}"
            if isinstance(entry, dict) else str(entry)
            for entry in errors)
        if removed:
            result_value = 'partial'
            paths_text = ', '.join(surviving_paths) or ', '.join(
                str(e.get('path', '')) for e in errors if isinstance(e, dict))
            message = ('Removal was incomplete; surviving path(s): '
                       f'{paths_text}')
        else:
            result_value = 'error'
            message = (f'Could not remove {el.file_path}: {detail}'
                       if detail else
                       f'Could not remove {el.file_path}')
        if json_output:
            document = {
                'schema_version': constants.JSON_SCHEMA_VERSION,
                'result': result_value,
                'message': message,
                'error': detail or message,
                'surviving_paths': surviving_paths,
                'removed_paths': list(removed),
                'app': _make_app_json(el),
            }
            _print_json(document)
        else:
            print(message, file=sys.stderr)
        return EXIT_ERROR

    manifest = removal_undo.save_removal(
        desktop_id=desktop_id,
        file_path=el.file_path,
        removed=removed,
        trashed=removal.get('trashed') or [],
        config_snapshot=config_snapshot,
        name=el.name,
        desktop_file_path=desktop_file_path)
    restorable = manifest is not None

    message = f'{el.file_path} was removed successfully'
    if json_output:
        _print_json({
            'schema_version': constants.JSON_SCHEMA_VERSION,
            'result': 'removed',
            'message': message,
            'restorable': restorable,
            'app': _make_app_json(el),
        })
    else:
        print(message)
    return EXIT_OK


def cmd_undo_remove(args: list) -> int:
    _reject_unknown_options(args, {'--json'})
    json_output = '--json' in args
    positional = _remove_flag_value(args, ['--json'])
    if not positional:
        raise UsageError(
            'missing argument: --undo-remove <name-or-desktop-id>')

    try:
        outcome = removal_undo.restore_last_removal(positional[0])
    except removal_undo.UndoRemoveError as e:
        message = str(e)
        if json_output:
            _print_json({
                'schema_version': constants.JSON_SCHEMA_VERSION,
                'result': 'error',
                'message': message,
                'error': message,
                'restored_paths': [],
            })
        else:
            print(f'Error: {message}', file=sys.stderr)
        return EXIT_ERROR

    record = outcome['record']
    restored_paths = outcome['restored_paths']
    el = None
    try:
        for candidate in appimage_provider.list_installed():
            if candidate.file_path == record['file_path']:
                el = candidate
                break
    except Exception:
        logging.exception('Could not reload restored app for the response')
    if el is None:
        desktop_path = record.get('desktop_file_path') or ''
        if not desktop_path and record.get('desktop_id'):
            desktop_path = os.path.join(
                constants.user_applications_dir(), record['desktop_id'])
        app_config = (record.get('config') or {}).get('app') or {}
        el = AppImageListElement(
            name=(record.get('name')
                  or os.path.basename(record['file_path'])),
            description='', provider='AppImage',
            installed_status=InstalledStatus.INSTALLED,
            file_path=record['file_path'],
            desktop_file_path=desktop_path or None,
            version=app_config.get('version') or None)
    app_json = _make_app_json(el)

    message = 'Removed app restored'
    if json_output:
        _print_json({
            'schema_version': constants.JSON_SCHEMA_VERSION,
            'result': 'restored',
            'message': message,
            'restored_paths': restored_paths,
            'app': app_json,
        })
    else:
        print(message)
    return EXIT_OK


# The icon display gate: the panel probes candidates in png-then-svg
# order next to the AppImage (`dirname(path)/.icons/<basename-without-
# extension>`), and AppRow loads the listing's verified `icon_base`. A
# candidate that fails to DECODE makes the Image fall through to the next
# one, so verifying only the first existing candidate let an unproved
# .svg reach the shell's decoder. Each existing candidate therefore
# carries its OWN verdict; a candidate without `true` is never offered.
_ICON_EXTENSIONS = ('.png', '.svg')


def _listing_icon_base(el) -> str:
    """The exact extension-less icon base next to this AppImage
    (`dirname(path)/.icons/<stem>`), or '' when the directory is not a
    safe, verified candidate directory.

    QML loads `<icon_base>.<ext>`, so deriving this from the app's own
    path (not the managed folder) keeps the gate and the shell on the same
    directory for external-folder apps too. A symlinked `.icons` directory
    is refused the same way the sweep refuses it, and the candidate stem
    must be one flat component."""
    path = getattr(el, 'file_path', '') or ''
    if not isinstance(path, str) or not path or '\x00' in path:
        return ''
    if not os.path.isabs(path):
        return ''
    name = os.path.basename(path)
    # Same stem rule as lib/Model.js basenameNoExt: drop a last-dot
    # extension only when the dot is not the leading character.
    dot = name.rfind('.')
    stem = name[:dot] if dot > 0 else name
    if not stem or stem in ('.', '..') or os.path.basename(stem) != stem:
        return ''
    icons_dir = os.path.join(os.path.dirname(path), '.icons')
    if os.path.islink(icons_dir) or not os.path.isdir(icons_dir):
        return ''
    base = os.path.join(icons_dir, stem)
    if os.path.dirname(base) != icons_dir:
        return ''
    return base


def _listing_icon_verdicts(el, reg: dict, dirty: list, base: str = None) -> dict:
    """Per-candidate verdicts: `{"png": bool, "svg": bool}`, one key per
    EXISTING candidate under the app's own `.icons` directory. Every
    registry mutation appends to `dirty`, which the listing persists once
    after the loop. No icon file at all (or no safe directory) means {}.
    Never raises."""
    if base is None:
        base = _listing_icon_base(el)
    if not base:
        return {}
    verdicts = {}
    for ext in _ICON_EXTENSIONS:
        candidate = base + ext
        if os.path.lexists(candidate):
            verdicts[ext[1:]] = janitor.verify_retained_icon(
                candidate, reg, dirty)
    return verdicts


# ------------------------------------------------------- update commands
