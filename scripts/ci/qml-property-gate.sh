#!/bin/bash
# qml-property-gate.sh — permanent CI gate for QML property assignments.
#
# A QML assignment to a property the target type does not declare is a
# COMPILE error, not a warning: the whole component fails to load. For a
# plugin panel that is silent and fatal at once — the omarchy shell's Loader
# error handler calls `errorString()` as a function (shell.qml), so the real
# load error is swallowed and the only symptom is a bar button that does
# nothing when pressed.
#
# That is exactly how the panel stayed dead from v0.6.3 to v0.6.8: Panel.qml
# assigned `foreground:` / `accent:` to SafeTextField, which never declared
# them, so Panel.qml never compiled.
#
# This gate is the static half of the fix: every property the plugin assigns
# to one of its OWN components (SafeTextField.qml, ThemeIcon.qml) must be
# declared by that component (or inherited from its base type), and every
# `id.member` read/write/call on a local component must name a declared
# property, signal or function. The runtime half is
# scripts/ci/qml-compile-check.sh, which actually compiles the QML with the
# real Quickshell engine (CI runs it headless in a pinned Arch container).
#
# Dependency-free by design (PRD §2): bash + python3 stdlib only.
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd -- "$REPO_ROOT"

FAILED=""

if python3 - <<'PY'
import re
import sys
from pathlib import Path

ROOT = Path.cwd()
QML = sorted(ROOT.glob('*.qml'))

errors = []


def err(rule, path, lineno, msg):
    rel = path.relative_to(ROOT)
    where = f'{rel}:{lineno}' if lineno else str(rel)
    errors.append(where)
    print(f'::error::[{rule}] {where}: {msg}')


def strip_comments_and_strings(text):
    """Blank out // and /* */ comments and string literal contents while
    preserving newlines, so line numbers stay true and a brace inside a
    string cannot confuse the block matcher."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '/' and i + 1 < n and text[i + 1] == '/':
            while i < n and text[i] != '\n':
                out.append(' ')
                i += 1
            continue
        if c == '/' and i + 1 < n and text[i + 1] == '*':
            while i < n and not (text[i] == '*' and i + 1 < n and text[i + 1] == '/'):
                out.append('\n' if text[i] == '\n' else ' ')
                i += 1
            out.append('  ')
            i += 2
            continue
        if c in '"\'':
            quote = c
            out.append(' ')
            i += 1
            while i < n and text[i] != quote:
                if text[i] == '\\':
                    out.append(' ')
                    i += 1
                    if i < n:
                        out.append('\n' if text[i] == '\n' else ' ')
                        i += 1
                    continue
                out.append('\n' if text[i] == '\n' else ' ')
                i += 1
            out.append(' ')
            i += 1
            continue
        out.append(c)
        i += 1
    return ''.join(out)


# Members every QML object has (Item + QObject basics), plus the ones a
# TextField inherits from TextInput / Qt Quick Controls.
ITEM_MEMBERS = {
    'id', 'objectName', 'parent', 'children', 'visible', 'opacity', 'enabled',
    'width', 'height', 'implicitWidth', 'implicitHeight', 'anchors', 'margins',
    'anchors.fill', 'anchors.centerIn', 'transform', 'scale', 'rotation',
    'opacity', 'clip', 'antialiasing', 'layer', 'z', 'focus', 'activeFocus',
    'activeFocusOnTab', 'focusPolicy', 'Component', 'state', 'states',
    'transitions', 'font', 'padding', 'leftPadding', 'rightPadding',
    'topPadding', 'bottomPadding', 'background', 'contentItem', 'Keys',
    'property', 'signal', 'readonly', 'default', 'required', 'function',
    'Connections', 'Binding', 'Number', 'Qt', 'Math', 'JSON', 'Date', 'Color',
    'nextItemInFocusChain', 'forceActiveFocus', 'update', 'grabToImage',
    'mapFromItem', 'mapToItem', 'contains', 'destroy', 'toString',
}

TEXTFIELD_MEMBERS = ITEM_MEMBERS | {
    'text', 'placeholderText', 'placeholderTextColor', 'color',
    'selectionColor', 'selectedTextColor', 'selection', 'selectedText',
    'cursorPosition', 'cursorRectangle', 'readOnly', 'echoMode', 'validator',
    'inputMask', 'inputMethodHints', 'maximumLength', 'selectByMouse',
    'selectByKeyboard', 'tabStopBehavior', 'renderType', 'horizontalAlignment',
    'verticalAlignment', 'acceptableInput', 'inputMethodComposing',
    'preeditText', 'preeditTextFormat', 'inputMethodQuery', 'passwordCharacter',
    'insertBehavior', 'selectedTextFormat', 'horizontalAlignment',
    'verticalAlignment', 'wrapMode', 'maskFormat', 'maskData',
    'accepted', 'editingFinished', 'textChanged', 'textEdited',
    'activeFocusChanged', 'hoveredChanged', 'cursorPositionChanged',
    'selectionChanged', 'acceptedChanged', 'preeditTextChanged',
    'onAccepted', 'onEditingFinished', 'onTextChanged', 'onTextEdited',
    'onActiveFocusChanged', 'onHoveredChanged', 'onCursorPositionChanged',
    'onSelectionChanged', 'onPressed', 'onReleased', 'onVisibleChanged',
    'onEnabledChanged', 'onWidthChanged', 'onHeightChanged',
    # Inherited TextInput methods SafeTextField's context menu calls. No
    # native cut/paste: those must stay on its bounded programmatic path.
    'copy', 'selectAll',
}

# Members the shell's BorderSurface inherits on top of the Item basics —
# the base type of the panel's card components (ticket #55 extraction).
BORDER_MEMBERS = ITEM_MEMBERS | {
    'color', 'radius', 'borderSpec', 'padding',
}

# Column members the AppRow delegate relies on.
COLUMN_MEMBERS = ITEM_MEMBERS | {
    'spacing',
}

# The plugin's own component types: name -> (file, base type members).
LOCAL_TYPES = {
    'SafeTextField': ('SafeTextField.qml', TEXTFIELD_MEMBERS),
    'ThemeIcon': ('ThemeIcon.qml', ITEM_MEMBERS),
    'PythonDependencyCard': ('PythonDependencyCard.qml', BORDER_MEMBERS),
    'ForceQuitCard': ('ForceQuitCard.qml', BORDER_MEMBERS),
    'UpdateAllCard': ('UpdateAllCard.qml', BORDER_MEMBERS),
    'SettingsCard': ('SettingsCard.qml', BORDER_MEMBERS),
    'PreviewCard': ('PreviewCard.qml', BORDER_MEMBERS),
    'IntegratePicker': ('IntegratePicker.qml', BORDER_MEMBERS),
    'CardHeader': ('CardHeader.qml', ITEM_MEMBERS),
    'AppRow': ('AppRow.qml', COLUMN_MEMBERS),
    'PanelJobs': ('PanelJobs.qml', ITEM_MEMBERS),
    'PanelIntegrate': ('PanelIntegrate.qml', ITEM_MEMBERS),
    'PanelUpdates': ('PanelUpdates.qml', ITEM_MEMBERS),
    'PanelSourceEditor': ('PanelSourceEditor.qml', ITEM_MEMBERS),
    'PanelPython': ('PanelPython.qml', ITEM_MEMBERS),
    'PanelSettings': ('PanelSettings.qml', ITEM_MEMBERS),
}

DECL_RE = re.compile(r'^\s*(?:required\s+|default\s+)*(?:readonly\s+)?'
                      r'(property|signal)\b')
PROP_RE = re.compile(r'^\s*(?:(?:default|required)\s+)?(?:readonly\s+)?'
                     r'property\s+\w+\s+(\w+)')
SIGNAL_RE = re.compile(r'^\s*signal\s+(\w+)')
FUNC_RE = re.compile(r'^\s*function\s+(\w+)\s*\(')
ASSIGN_RE = re.compile(r'^(\s*)([A-Za-z_]\w*)\s*:')
HANDLER_RE = re.compile(r'^(\s*)on([A-Z]\w*)\s*:')


def declared_members(path):
    text = path.read_text(encoding='utf-8')
    props, signals, funcs = set(), set(), set()
    for line in text.splitlines():
        m = PROP_RE.match(line)
        if m:
            props.add(m.group(1))
        m = SIGNAL_RE.match(line)
        if m:
            signals.add(m.group(1))
        m = FUNC_RE.match(line)
        if m:
            funcs.add(m.group(1))
    return props, signals, funcs


def block_ranges(text, type_name):
    """Yield (start, end) offsets of every `TypeName { ... }` block."""
    for m in re.finditer(r'\b' + re.escape(type_name) + r'\s*\{', text):
        depth = 0
        i = m.end() - 1
        while i < len(text):
            if text[i] == '{':
                depth += 1
            elif text[i] == '}':
                depth -= 1
                if depth == 0:
                    yield m.start(), i
                    break
            i += 1


def depth_of(text, offset):
    """Brace depth at `offset`, counting from the start of the file."""
    depth = 0
    for c in text[:offset]:
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
    return depth


component_members = {}
for type_name, (file_name, inherited) in LOCAL_TYPES.items():
    component = ROOT / file_name
    if not component.is_file():
        err('qml-property-gate', ROOT, None,
            f'local component {file_name} is missing — the gate cannot '
            'verify assignments or id references to it')
        continue
    own_props, own_signals, own_funcs = declared_members(component)
    component_members[type_name] = (
        own_props | own_signals | own_funcs | inherited)

file_types = {file_name: type_name
              for type_name, (file_name, _) in LOCAL_TYPES.items()}
stripped_by_path = {
    path: strip_comments_and_strings(path.read_text(encoding='utf-8'))
    for path in QML
}


def direct_id(text, start, end):
    """The `id: name` declared directly by a block (not a child block)."""
    base_depth = depth_of(text, start)
    for m in re.finditer(r'(?<![\w.])id\s*:\s*([A-Za-z_]\w*)',
                         text[start:end]):
        if depth_of(text, start + m.start()) == base_depth + 1:
            return m.group(1)
    return None


def root_id(text):
    for m in re.finditer(r'(?<![\w.])id\s*:\s*([A-Za-z_]\w*)', text):
        if depth_of(text, m.start()) == 1:
            return m.group(1)
    return None


# Rule 1b: `id.member` reads, writes and calls on a local component must name
# a member that component actually declares (or inherits). The old
# instantiation-assignment check only saw `editInterval: ...` at the
# instantiation site; a reference like `settingsCard.editInterval` inside
# SettingsCard.qml passed even when the component never declared the member.
for path in QML:
    text = stripped_by_path[path]
    id_types = {}
    root_type = file_types.get(path.name)
    if root_type in component_members:
        ident = root_id(text)
        if ident:
            id_types[ident] = root_type
    for type_name in LOCAL_TYPES:
        if type_name not in component_members:
            continue
        for start, end in block_ranges(text, type_name):
            ident = direct_id(text, start, end)
            if ident:
                id_types[ident] = type_name
    for ident, type_name in sorted(id_types.items()):
        known = component_members[type_name]
        component_file = LOCAL_TYPES[type_name][0]
        seen = set()
        pattern = re.compile(
            r'\b' + re.escape(ident) + r'\s*\.\s*([A-Za-z_]\w*)')
        for m in pattern.finditer(text):
            member = m.group(1)
            if member in known:
                continue
            lineno = text.count('\n', 0, m.start()) + 1
            key = (lineno, member)
            if key in seen:
                continue
            seen.add(key)
            err('qml-property-gate', path, lineno,
                f'{ident} ({type_name}) has no member "{member}" — '
                f'{type_name} declares no property, signal or function named '
                f'"{member}"; declare it in {component_file} or stop '
                f'referencing {ident}.{member} (QML reads undefined and '
                'writes fail, so the panel silently misbehaves at runtime)')

# Rule 1a: every property assigned when instantiating one of our own
# components must be declared by that component (or inherited from its base).
for type_name, (file_name, inherited) in LOCAL_TYPES.items():
    if type_name not in component_members:
        continue
    own_props, own_signals, _ = declared_members(ROOT / file_name)
    known = own_props | own_signals | inherited

    for path in QML:
        if path.name == file_name:
            continue  # the component's own body may assign to itself
        text = stripped_by_path[path]
        for start, end in block_ranges(text, type_name):
            base_depth = depth_of(text, start)
            body = text[start:end]
            offset = start
            for raw_line in body.split('\n'):
                line_no = text.count('\n', 0, offset) + 1
                offset += len(raw_line) + 1
                if not raw_line.strip():
                    continue
                if DECL_RE.match(raw_line):
                    continue  # a declaration, not an assignment
                # Only fragments that are bindings of THIS block: exactly
                # one brace level past the block's opening (deeper lines
                # belong to child objects, checked via their own type).
                # Measured PER FRAGMENT, never per line: a whole block on
                # one line starts at the parent's depth, so a line-level
                # check skips every binding it carries — that is how a
                # single-line `Panel { id: p; panel: root }` escaped the
                # gate entirely. QML cannot put a `;` inside a binding
                # value and strings/comments are already blanked, so the
                # `;` split is exact.
                line_start = offset - len(raw_line) - 1
                scan = 0
                for fragment in raw_line.split(';'):
                    fstart = line_start + scan
                    scan += len(fragment) + 1
                    if depth_of(text, fstart) != base_depth + 1:
                        continue
                    m = HANDLER_RE.match(fragment)
                    if m:
                        # `onFoo` binds to signal `foo` or to the change
                        # handler of property `foo` (signal `fooChanged`).
                        raw_name = m.group(2)
                        name = raw_name[0].lower() + raw_name[1:]
                        if name not in known and f'{name}Changed' not in known:
                            err('qml-property-gate', path, line_no,
                                f'{type_name} has no signal/property "{name}" — '
                                'QML rejects the assignment at compile time and '
                                'the whole panel fails to load')
                        continue
                    m = ASSIGN_RE.match(fragment)
                    if not m:
                        continue
                    name = m.group(2)
                    if name in ('property', 'signal', 'readonly', 'default',
                                'required', 'function', 'id'):
                        continue
                    if name not in known:
                        err('qml-property-gate', path, line_no,
                            f'{type_name} has no property "{name}" — QML rejects '
                            'the assignment at compile time and the whole panel '
                            'fails to load (declare it in '
                            f'{file_name} or stop assigning it)')

if not QML:
    err('qml-property-gate', ROOT, None, 'no root QML files found')

if errors:
    print(f'\nqml-property-gate: FAIL ({len(errors)} error(s))')
    sys.exit(1)
print('qml-property-gate: PASS (local QML components expose every '
      'property assigned to them and every id.member referenced on them)')
PY
then
  :
else
  FAILED="qml-property-gate"
fi

# Rule 2: no `required property` anywhere in the plugin's QML. A required
# property on a Repeater/ListView delegate is only auto-initialized by some
# Qt versions' delegate machinery — on this shell's Qt the delegate fails to
# instantiate ("Required property modelData was not initialized" →
# "Cannot create delegate"), and since qml-compile-check compiles without
# instantiating, the panel shipped green with an EMPTY APP LIST
# (2026-10-27, AppRow.qml's modelData). Delegate data must arrive through a
# plain property the instantiation site assigns explicitly.
if python3 - <<'PY'
import sys
from pathlib import Path

ROOT = Path.cwd()
QML = sorted(ROOT.glob('*.qml'))
errors = []
for path in QML:
    for lineno, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith('//') or stripped.startswith('*'):
            continue
        if stripped.startswith('required property'):
            errors.append(f'{path.name}:{lineno}')
            print(f'::error::[qml-no-required-prop] {path.name}:{lineno}: '
                  'required properties are never auto-initialized on this '
                  'Qt (delegate instantiation fails, qml-compile-check cannot '
                  'see it) — declare a plain property and assign it at the '
                  'instantiation site')
if errors:
    print(f'\nqml-no-required-prop: FAIL ({len(errors)} error(s))')
    sys.exit(1)
print('PASS: qml-no-required-prop (every component property is explicitly assigned)')
PY
then
  :
else
  FAILED="qml-no-required-prop"
fi

# Rule 3: an id is never a property of the object it names, so
# `root.<id>` (or a controller's `panel.<id>`) reads undefined and throws
# at runtime while the component still compiles: nothing above can see it.
# That is how the settings card's Cancel button and Escape died silently
# (Panel.qml called `root.settingsCtl.discardSettings()`, which is
# "TypeError: Cannot call method 'discardSettings' of undefined").
# Flag every such reference; use the id directly or expose a property alias.
if python3 - <<'PY'
import re
import sys
from pathlib import Path

ROOT = Path.cwd()
QML = sorted(ROOT.glob('*.qml'))
errors = []


def err(path, lineno, msg):
    where = f'{path.relative_to(ROOT)}:{lineno}'
    errors.append(where)
    print(f'::error::[qml-id-member-gate] {where}: {msg}')


def strip_comments_and_strings(text):
    out = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '/' and i + 1 < n and text[i + 1] == '/':
            while i < n and text[i] != '\n':
                out.append(' ')
                i += 1
            continue
        if c == '/' and i + 1 < n and text[i + 1] == '*':
            while i < n and not (text[i] == '*' and i + 1 < n
                                 and text[i + 1] == '/'):
                out.append('\n' if text[i] == '\n' else ' ')
                i += 1
            out.append('  ')
            i += 2
            continue
        if c == chr(34) or c == chr(39):
            quote = c
            out.append(' ')
            i += 1
            while i < n and text[i] != quote:
                if text[i] == chr(92):
                    out.append(' ')
                    i += 1
                    if i < n:
                        out.append('\n' if text[i] == '\n' else ' ')
                        i += 1
                    continue
                out.append('\n' if text[i] == '\n' else ' ')
                i += 1
            out.append(' ')
            i += 1
            continue
        out.append(c)
        i += 1
    return ''.join(out)


def depth_map(text):
    out = []
    depth = 0
    for c in text:
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
        out.append(depth)
    return out


ID_RE = re.compile(r'(?<![\w.])id\s*:\s*([A-Za-z_]\w*)')
PROP_RE = re.compile(r'^\s*(?:(?:default|required)\s+)*(?:readonly\s+)?'
                     r'property\s+(?:alias\s+)?[\w<>\[\].]+\s+([A-Za-z_]\w*)')
FUNC_RE = re.compile(r'^\s*function\s+([A-Za-z_]\w*)\s*\(')
SIGNAL_RE = re.compile(r'^\s*signal\s+([A-Za-z_]\w*)')

# Names an id could legitimately share with an inherited member of the base
# type; flagging those would be a false positive.
INHERITED = {
    'width', 'height', 'x', 'y', 'visible', 'enabled', 'opacity', 'parent',
    'children', 'focus', 'activeFocus', 'z', 'scale', 'rotation', 'clip',
    'objectName', 'contentItem', 'item', 'color', 'radius', 'padding',
    'implicitWidth', 'implicitHeight', 'font', 'text', 'spacing', 'state',
    'states', 'transitions', 'transform', 'layer', 'data', 'resources',
    'model', 'delegate', 'count', 'currentIndex', 'currentItem', 'screen',
}


def parse(path):
    text = strip_comments_and_strings(path.read_text(encoding='utf-8'))
    depths = depth_map(text)
    ids = {}
    for m in ID_RE.finditer(text):
        if m.start() < len(depths):
            ids.setdefault(m.group(1), depths[m.start()])
    members = set()
    for m in re.finditer(r'(?m)^.*$', text):
        if m.start() >= len(depths) or depths[m.start()] != 1:
            continue  # only the root object's own declarations
        for rx in (PROP_RE, FUNC_RE, SIGNAL_RE):
            mm = rx.match(m.group(0))
            if mm:
                members.add(mm.group(1))
    return text, ids, members


def flag(path, text, holder, ids, members, owner):
    pattern = re.compile(r'\b' + re.escape(holder)
                         + r'\s*\.\s*([A-Za-z_]\w*)')
    for m in pattern.finditer(text):
        name = m.group(1)
        if name in members or name in INHERITED or name not in ids:
            continue
        lineno = text.count('\n', 0, m.start()) + 1
        err(path, lineno,
            f'{holder}.{name} reads an id, not a member - "{name}" is an id '
            f'in {owner}, and a QML id is never a property of the object it '
            'names, so this reads undefined and throws at runtime (reference '
            'the id directly, or expose it through a property alias)')


parsed = {path: parse(path) for path in QML}
panel_path = ROOT / 'Panel.qml'

for path in QML:
    text, ids, members = parsed[path]
    for root_id in (name for name, depth in ids.items() if depth == 1):
        flag(path, text, root_id, ids, members, path.name)
    # Controllers reach the panel through a `property var panel`.
    if path != panel_path and panel_path in parsed \
            and re.search(r'property\s+var\s+panel\b', text):
        _, panel_ids, panel_members = parsed[panel_path]
        flag(path, text, 'panel', panel_ids, panel_members, 'Panel.qml')

if errors:
    print(f'\nqml-id-member-gate: FAIL ({len(errors)} error(s))')
    sys.exit(1)
print('PASS: qml-id-member-gate (no id is read as a member of the object '
      'it names)')
PY
then
  :
else
  FAILED="${FAILED:+$FAILED }qml-id-member-gate"
fi

if [ -n "$FAILED" ]; then
  printf 'FAIL: %s\n' "$FAILED"
  exit 1
fi
echo "PASS: qml-property-gate"
