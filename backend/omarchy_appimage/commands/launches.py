# launches.py — the --scan-launched and --dismiss-launch verbs.
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
#
# --scan-launched reports running local AppImages that are not integrated
# and not dismissed; --dismiss-launch records one path's current identity
# so the scan hides it until the file changes.

from .. import constants, launch_watch
from .envelope import (EXIT_OK, OperationError, UsageError, _print_json,
                       _reject_unknown_options, _remove_flag_value)


def cmd_scan_launched(args: list) -> int:
    _reject_unknown_options(args, {'--json'})
    json_output = '--json' in args
    positional = _remove_flag_value(args, ['--json'])
    if positional:
        raise UsageError(f'unexpected argument: {positional[0]!r}')

    launches = launch_watch.scan_launches()
    if json_output:
        _print_json({
            'schema_version': constants.JSON_SCHEMA_VERSION,
            'launches': [{
                'path': item['path'],
                'name': item['name'],
                'pid': item['pid'],
                'started': item['started'],
            } for item in launches],
        })
    else:
        for item in launches:
            print(f"{item['pid']}\t{item['path']}")
    return EXIT_OK


def cmd_dismiss_launch(args: list) -> int:
    _reject_unknown_options(args, {'--json'})
    json_output = '--json' in args
    positional = _remove_flag_value(args, ['--json'])
    if not positional:
        raise UsageError('missing argument: --dismiss-launch <path>')
    if len(positional) > 1:
        raise UsageError(f'unexpected argument: {positional[1]!r}')

    try:
        real = launch_watch.dismiss_launch(positional[0])
    except (OSError, ValueError) as e:
        raise OperationError(str(e))

    if json_output:
        _print_json({
            'schema_version': constants.JSON_SCHEMA_VERSION,
            'result': 'dismissed',
            'path': real,
        })
    else:
        print(f'Dismissed launches of {real}')
    return EXIT_OK
