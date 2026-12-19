# checks.py — the update-check verbs: --list-updates and
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
# --fetch-updates plus their shared core (_check_updates, the tri-state
# per-app walk) and the durable updates-state record they merge into.
#
# The record is the backend's memory of the last verdict: an entry present
# means a pending release is known. MERGE semantics — a definite verdict
# writes or deletes, an unknown verdict keeps the previous entry, and an
# app the walk could not see keeps its entry while its recorded path
# exists. --fetch-updates writes the record BEFORE the notify-send
# announcement, so a stale record can never re-announce the same release.
#
# Derived from GearLever (c) mijorus, GPL-3.0.

import logging
import os
import sys

from .. import constants, procs, settings
from ..updaters import UpdateManagerChecker
from ..utils import run_command
from .envelope import (EXIT_ERROR, EXIT_OK, OperationError, UsageError,
                       _capped_version, _make_app_json, _print_json,
                       _print_table, _reject_unknown_options,
                       _updates_state_key, appimage_provider)


def _update_signature(manager) -> str:
    """What changed about an update between two background checks."""
    return (str(manager.available_version or '') + '|'
            + str(manager.download_size or ''))


def _update_state_entry(manager) -> dict:
    """One app's remembered check result: the signature that drives
    notifications, the installability verdict, the AppImage path (so a
    later sweep can tell "this app is gone" from "this sweep could not
    list it"), and the pending release version. The listing silently
    skips an app whose desktop entry is momentarily unreadable, and
    forgetting its signature would re-notify for a release already seen."""
    entry = {'signature': _update_signature(manager),
             'installable': manager.installable()}
    el = getattr(manager, 'el', None)
    path = getattr(el, 'file_path', '') or ''
    if path:
        entry['path'] = path
    # the version the source named ('' when it names none), capped so the
    # durable record stays bounded; --list-installed echoes it on every
    # poll
    entry['version'] = _capped_version(manager.available_version)
    return entry


def _update_state_signature(entry):
    """The signature out of a stored entry.

    Legacy files map an app straight to the signature string; newer ones map
    it to a record. Both are read, so upgrading never loses the dedupe."""
    if isinstance(entry, dict):
        return str(entry.get('signature', ''))
    return str(entry or '')


def _source_was_consulted(manager) -> bool:
    """Did the check actually reach the source?

    A False verdict means "no newer release" only when the source could
    be consulted. A plain-URL static source answers False when its remote
    size is unknown, which is not "the installed file is the newest one";
    reading that as a verdict would retire a pending release nobody
    looked at.

    The evidence is the release the source offers (available_version), its
    size (download_size), or a digest-backed comparison (a zsync source
    compares the control file with the installed file)."""
    try:
        if manager.available_version is not None:
            return True
        if manager.download_size is not None:
            return True
        return manager.verification_method() == 'zsync-sha1'
    except Exception:
        logging.exception('could not read the update source state')
        return False


def _check_updates():
    """Every installed app's update verdict, plus the state keys of every
    installed app the walk saw.

    Each app's outcome is one of 'update' (a newer release), 'current'
    (no newer release, or no update source at all) or 'unknown' (the
    check raised, answered None, or the source could not be consulted).

    Returned as (element, manager, outcome) triples; `manager` is None for
    an app without an update source. Per-app errors are logged and
    skipped so one broken source cannot hide the others."""
    outcomes = []
    installed_keys = set()
    for el in appimage_provider.list_installed():
        installed_keys.add(_updates_state_key(el))
        manager = UpdateManagerChecker.check_url_for_app(el)
        if not manager:
            outcomes.append((el, None, 'current'))
            continue

        logging.debug('checking app %s with %s', el.file_path, manager.name)
        try:
            status = manager.is_update_available()
        except Exception:
            logging.exception('update check failed for %s', el.file_path)
            outcomes.append((el, manager, 'unknown'))
            continue

        # tri-state: only a definite True counts (None = not determinable)
        if status is True:
            # a verdict exists, so installability is reportable
            manager.checked = True
            outcomes.append((el, manager, 'update'))
        elif status is False and _source_was_consulted(manager):
            outcomes.append((el, manager, 'current'))
        else:
            outcomes.append((el, manager, 'unknown'))
    return outcomes, installed_keys


def _sweep_offline(outcomes: list) -> bool:
    """True when at least one app with an update source was checked and
    every such check stayed 'unknown' — no source could be reached.

    Reachability is decided per source by the sweep itself; there is no
    third-party connectivity preflight. An installation with no sources
    is not offline: it simply has nothing to check."""
    attempted = [outcome for _el, manager, outcome in outcomes
                 if manager is not None]
    return bool(attempted) and all(outcome == 'unknown'
                                   for outcome in attempted)


def _merge_updates_state(state: dict, outcomes: list,
                          installed_keys: set) -> dict:
    """The record after a check walk.

    MERGE, never replace: an app the walk did not see keeps its entry
    while the file it names still exists (an invisible app is not an
    uninstalled one), and an app whose verdict was not determinable keeps
    what the last successful check learned. Only a definite verdict
    changes the record: a newer release writes a fresh entry, "no newer
    release" retires it."""
    remembered = {}
    for key, value in state.items():
        if key in installed_keys:
            continue
        # Not listed: keep the entry while the file it names still exists
        path = value.get('path', '') if isinstance(value, dict) else ''
        if path and os.path.exists(path):
            remembered[key] = value
    for el, manager, outcome in outcomes:
        key = _updates_state_key(el)
        if outcome == 'update':
            remembered[key] = _update_state_entry(manager)
        elif outcome == 'current':
            remembered.pop(key, None)
        elif key in state:
            # the verdict was not determinable: keep what the last
            # successful check learned
            remembered[key] = state[key]
    return remembered


def refresh_verdict(el) -> None:
    """Re-check ONE app after its source was saved/unset and merge its
    verdict into the record (the sweep's merge rule). Best effort: a
    failure is logged and the stored entry is kept."""
    key = _updates_state_key(el)
    try:
        manager = UpdateManagerChecker.check_url_for_app(el)
        if manager is None:
            outcome = 'current'
        else:
            status = manager.is_update_available()
            if status is True:
                manager.checked = True
                outcome = 'update'
            elif status is False and _source_was_consulted(manager):
                outcome = 'current'
            else:
                outcome = 'unknown'
        with settings.updates_state_transaction():
            state = settings.load_updates_state()
            if outcome == 'update':
                state[key] = _update_state_entry(manager)
            elif outcome == 'current':
                state.pop(key, None)
            _save_updates_state(state)
    except Exception as e:
        logging.warning('post-save verdict refresh failed: %s', e)


def _save_updates_state(state: dict) -> bool:
    """Write the update record. Never fatal: a failed write is logged and
    the caller decides what a stale record means (a sweep still exits 0)."""
    try:
        settings.save_updates_state(state)
        return True
    except Exception as e:
        logging.warning('saving updates state failed: %s', e)
        return False


def cmd_list_updates(args: list) -> int:
    _reject_unknown_options(args, {'--json'})
    json_output = '--json' in args

    outcomes, installed_keys = _check_updates()
    if _sweep_offline(outcomes):
        if json_output:
            _print_json({
                'schema_version': constants.JSON_SCHEMA_VERSION,
                'result': 'error',
                'error': 'Internet connection not available',
            })
        else:
            print('Internet connection not available', file=sys.stderr)
        return EXIT_ERROR

    updates = [(el, manager) for el, manager, outcome in outcomes
               if outcome == 'update']

    # The record is the backend's memory of the last verdict: both check
    # verbs write it, so a later listing reports the pending release
    # without asking the network again. A failed write is logged, never
    # fatal. The whole load/merge/save runs under the cross-process lock so
    # a concurrent sweep or update cannot lose an entry.
    with settings.updates_state_transaction():
        state = settings.load_updates_state()
        remembered = _merge_updates_state(state, outcomes, installed_keys)
        _save_updates_state(remembered)

    if json_output:
        scan = procs._cached_probe()
        _print_json({
            'schema_version': constants.JSON_SCHEMA_VERSION,
            'updates': [_make_app_json(
                el, manager=manager, probe=scan,
                pending=remembered.get(_updates_state_key(el)))
                for el, manager in updates],
        })
        return EXIT_OK

    if not updates:
        print('No updates available')
        return EXIT_OK

    rows = [[f'{el.name} [Update available, {manager.name}]', el.file_path]
            for el, manager in updates]
    _print_table(rows)
    return EXIT_OK


def cmd_fetch_updates(args: list) -> int:
    """One-shot background update check: never fails hard, and sends a
    single notify-send when updates NEWER than the last check are seen.
    The QML timer service invokes this every
    update_check_interval_minutes."""
    _reject_unknown_options(args, {'--json'})
    json_output = '--json' in args

    outcomes, installed_keys = _check_updates()
    if _sweep_offline(outcomes):
        # no hard failure: the service just skips this round and leaves
        # the durable record untouched
        if json_output:
            _print_json({
                'schema_version': constants.JSON_SCHEMA_VERSION,
                'updates': [],
                'notified': False,
                'offline': True,
            })
        else:
            print('Internet connection not available', file=sys.stderr)
        return EXIT_OK

    updates = [(el, manager) for el, manager, outcome in outcomes
               if outcome == 'update']

    # The record is written BEFORE the announcement: a failed write means
    # this sweep learned nothing durable, so nothing is announced, and the
    # next sweep cannot announce the same release again. A state-file
    # failure must not fail the sweep (CONTRACT.md: --fetch-updates
    # always exits 0). The lock spans load + "new update" comparison +
    # merge + save, so concurrent sweeps cannot both announce or overwrite
    # each other's entries.
    with settings.updates_state_transaction():
        state = settings.load_updates_state()
        new_updates = [(el, manager) for el, manager in updates
                       if _update_signature(manager)
                       != _update_state_signature(
                           state.get(_updates_state_key(el)))]

        remembered = _merge_updates_state(state, outcomes, installed_keys)
        written = _save_updates_state(remembered)

    notified = False
    if new_updates:
        if not written:
            logging.warning('not announcing the updates: the update record '
                            'could not be written')
        else:
            body = (f'{len(new_updates)} update(s) available — click the '
                    'AppImage icon in the bar.')
            try:
                result = run_command(
                    ['notify-send', '-a', constants.APP_NAME,
                     '--expire-time=5000', 'AppImage updates available',
                     body],
                    check=False)
                notified = result.returncode == 0
            except Exception as e:
                logging.warning('notify-send failed: %s', e)

    if json_output:
        scan = procs._cached_probe()
        _print_json({
            'schema_version': constants.JSON_SCHEMA_VERSION,
            'updates': [_make_app_json(
                el, manager=manager, probe=scan,
                pending=remembered.get(_updates_state_key(el)))
                for el, manager in updates],
            'notified': notified,
            'offline': False,
        })
    else:
        if updates:
            print(f'{len(updates)} update(s) available')
        else:
            print('No updates available')
    return EXIT_OK


