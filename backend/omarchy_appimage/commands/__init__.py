# commands — per-verb CLI command modules.
# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
#
# One concern per module; the shared envelope helpers (JSON printing,
# option validation, target resolution, the app-object normaliser and the
# singletons every verb reads) live in envelope.py. cli.py is only the
# dispatch facade (USAGE, COMMANDS, main()); modules call each other's
# defining symbols directly, and tests patch those defining modules.
