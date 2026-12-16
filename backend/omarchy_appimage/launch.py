# Released under the GNU GPL-3.0 — see the repo's LICENSE for terms.
"""The one launch-command builder.

Every place that writes or spawns a launch builds its command through this
module, so a change to the launch environment happens here and nowhere
else.

Two serialisations of the same command exist: the desktop file's ``Exec=``
line (every token desktop-quoted, standalone field codes kept verbatim) and
``shlex.join(launch_argv(...))`` (every token quoted), which is what the
repair path writes.

``panel_launch_argv`` is the token list the panel spawns: exec arguments
parsed with shlex (whitespace fallback on parse error) with the desktop
field codes dropped, because the panel has no file or URL to hand over.
"""

import os
import re
import shlex
import sys

DESKTOPINTEGRATION_ENV = 'DESKTOPINTEGRATION=1'

# The scale-aware entry point: the desktop entry's `Exec=` invokes
# `<python> <backend>/main.py --exec-with-scale <image> [args]` instead of
# the raw image, so a launcher click gets the focused monitor's scale. The
# backend directory is recorded per app in apps.ini and rebuilt from the
# CURRENT directory by the install and repair paths, so a plugin update
# that moves the directory re-points existing entries.
EXEC_SCALE_FLAG = '--exec-with-scale'
ENTRY_POINT_SCRIPT = 'main.py'

# Exact-match desktop field codes (Exec spec): dropped on launch because
# nothing can fill them. A partial match (%U1, file%U) is a real argument.
_FIELD_CODE = re.compile(r'%[fFuUicdk]')

# An env assignment as `env` writes it: a single safe NAME=value token
# with a bare variable name and no whitespace, control characters or quotes
# (never a path — a path can carry '=' and is not an assignment).
_ENV_ASSIGNMENT = re.compile(
    r'[A-Za-z_][A-Za-z0-9_]*=[^\s\x00-\x1f"\']*')
_ENV_PREFIX = re.compile(r'[A-Za-z_][A-Za-z0-9_]*=')

# Reserved characters in a desktop Exec argument (Desktop Entry spec), plus
# C0 controls: any token containing one must be double-quoted. Inside the
# quotes only backslash, double quote, dollar and backtick are escapes.
_EXEC_RESERVED = frozenset(' \t\n\r"\'\\><~|&;$*?#()`')


def _desktop_quote(token):
    """Quote one desktop Exec token safely; standalone field codes stay
    verbatim so the launcher can expand or drop them."""
    if _FIELD_CODE.fullmatch(token):
        return token
    if token and not any(ch in _EXEC_RESERVED or ord(ch) < 0x20
                         or ord(ch) == 0x7f for ch in token):
        return token
    escaped = (token.replace('\\', '\\\\').replace('"', '\\"')
               .replace('$', '\\$').replace('`', '\\`'))
    return f'"{escaped}"'


def _desktop_join(tokens):
    return ' '.join(_desktop_quote(token) for token in tokens)


def _split_desktop_exec(text):
    """Split a desktop Exec line into tokens, accepting the desktop
    double-quote escapes and the shlex single-quote form older entries
    used. Raises ValueError for an unterminated quote or trailing
    backslash."""
    tokens = []
    current = []
    in_token = False
    quote = None
    index = 0
    while index < len(text):
        char = text[index]
        if quote is not None:
            if char == '\\' and quote == '"':
                if index + 1 >= len(text):
                    raise ValueError('trailing backslash')
                nxt = text[index + 1]
                if nxt in ('"', '\\', '$', '`'):
                    current.append(nxt)
                else:
                    current.append('\\')
                    current.append(nxt)
                index += 2
                continue
            if char == quote:
                quote = None
                in_token = True
                index += 1
                continue
            current.append(char)
            index += 1
            continue
        if char.isspace():
            if in_token:
                tokens.append(''.join(current))
                current = []
                in_token = False
            index += 1
            continue
        if char in ('"', "'"):
            quote = char
            in_token = True
            index += 1
            continue
        if char == '\\':
            if index + 1 >= len(text):
                raise ValueError('trailing backslash')
            current.append(text[index + 1])
            in_token = True
            index += 2
            continue
        current.append(char)
        in_token = True
        index += 1
    if quote is not None:
        raise ValueError('unterminated quote')
    if in_token:
        tokens.append(''.join(current))
    return tokens


def merge_env_variables(current, previous):
    """The install path's env-variable precedence: the updating app's own
    variables are adopted wholesale when it has any, and
    DESKTOPINTEGRATION=1 is appended when no variable carries the name.

    Returns ``(variables, changed)``; ``changed`` tells the writer whether
    the ``Exec`` line must be rewritten.
    """
    if previous:
        env_variables = list(previous)
        changed = True
    else:
        env_variables = list(current)
        changed = False
    if not any(v.startswith('DESKTOPINTEGRATION=') for v in env_variables):
        env_variables.append(DESKTOPINTEGRATION_ENV)
        changed = True
    return env_variables, changed


def launch_argv(image_path, exec_arguments, env_variables=(
        DESKTOPINTEGRATION_ENV,)):
    """The launch command as argv tokens: ``env`` prefix, then the image,
    then the (already parsed) arguments verbatim."""
    return ['env', *env_variables, image_path, *exec_arguments]


def launch_exec_text(image_path, exec_arguments, env_variables):
    """The desktop file's ``Exec=`` text: ``env VAR=...`` prefix, the
    image path and arguments, every token desktop-quoted. An empty
    environment drops the prefix entirely."""
    tokens = [image_path, *exec_arguments]
    if env_variables:
        tokens = ['env', *env_variables, *tokens]
    return _desktop_join(tokens)


def entry_point_script(backend_dir) -> str:
    """The absolute path of the scale-aware entry point inside
    `backend_dir` (the plugin's backend directory)."""
    return os.path.join(backend_dir, ENTRY_POINT_SCRIPT)


def entry_point_argv(backend_dir, image_path, exec_arguments,
                     env_variables=(DESKTOPINTEGRATION_ENV,),
                     python_executable=None):
    """The entry-point launch command as argv tokens: optional `env`
    prefix, `<python> <backend>/main.py`, the `--exec-with-scale` flag,
    the image, then the (already parsed) arguments verbatim."""
    python = python_executable or sys.executable
    tokens = [python, entry_point_script(backend_dir), EXEC_SCALE_FLAG,
              image_path, *exec_arguments]
    if env_variables:
        tokens = ['env', *env_variables, *tokens]
    return tokens


def entry_point_exec_text(backend_dir, image_path, exec_arguments,
                          env_variables=(DESKTOPINTEGRATION_ENV,),
                          python_executable=None):
    """The desktop file's ``Exec=`` text for the entry-point launch: the
    same serialization rules as ``launch_exec_text`` (every token
    desktop-quoted, standalone desktop field codes preserved verbatim). An
    empty environment drops the ``env`` prefix entirely."""
    python = python_executable or sys.executable
    tokens = [python, entry_point_script(backend_dir), EXEC_SCALE_FLAG,
              image_path, *exec_arguments]
    if env_variables:
        tokens = ['env', *env_variables, *tokens]
    return _desktop_join(tokens)


def parse_entry_point_exec(exec_text):
    """Read back an ``Exec=`` written by ``entry_point_exec_text``.

    Returns ``{'env_variables', 'image_path', 'arguments'}`` or None when
    the text is not the entry-point shape. The env assignments are
    recognised between ``env`` and the interpreter only, a single safe
    NAME=value token, never a path."""
    try:
        tokens = _split_desktop_exec(exec_text)
    except ValueError:
        return None
    index = 1 if tokens and tokens[0] == 'env' else 0
    env_variables = []
    while index < len(tokens):
        token = tokens[index]
        if _ENV_ASSIGNMENT.fullmatch(token):
            env_variables.append(token)
            index += 1
            continue
        if _ENV_PREFIX.match(token):
            return None
        break
    remaining = tokens[index:]
    if len(remaining) < 4:
        return None
    _python, script, flag, image_path = remaining[:4]
    if flag != EXEC_SCALE_FLAG or not script.endswith(ENTRY_POINT_SCRIPT):
        return None
    return {'env_variables': env_variables, 'image_path': image_path,
            'arguments': list(remaining[4:])}


def _panel_exec_args(exec_arguments_text):
    """The image's own launch tokens, parsed with shlex (whitespace split
    only when the string cannot be parsed) with the desktop field codes
    dropped — the shared token set behind both panel keys (`launch_argv`,
    `launch_scale_argv`)."""
    try:
        args = shlex.split(exec_arguments_text)
    except ValueError:
        args = exec_arguments_text.split()
    return [a for a in args if not _FIELD_CODE.fullmatch(a)]


def panel_launch_argv(image_path, exec_arguments_text):
    """The argv the panel spawns: ``launch_argv`` over the reported
    exec-argument string parsed with shlex, with the desktop field codes
    dropped."""
    return launch_argv(image_path, _panel_exec_args(exec_arguments_text))


def panel_exec_scale_argv(image_path, exec_arguments_text):
    """The argv tail for the backend's ``--exec-with-scale`` entry point:
    the image followed by its own arguments, the same token set
    ``panel_launch_argv`` places behind the ``env`` prefix. The panel
    spawns ``[backendCommand..., '--exec-with-scale', *this]``; the verb
    stamps ``DESKTOPINTEGRATION=1`` itself (the detached spawn cannot
    carry env vars), so no env prefix belongs here."""
    return [image_path, *_panel_exec_args(exec_arguments_text)]
