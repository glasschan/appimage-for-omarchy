import QtQuick
import QtQuick.Controls
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons

// Clipboard-safe single-line text field for plugin forms (a qs.Ui.TextField
// drop-in with a value/edited pair instead of text/onTextChanged).
//
// Qt 6.12 automatically retrieves foreign clipboard text on every clipboard
// change for any QQuickTextInput with readOnly: false. No paste action, no
// aggregate byte limit, no deadline, so a hostile clipboard provider can stall
// or exhaust the shared Omarchy shell process while any editable input is
// alive. `readOnly` is the only switch for that hook, so this field is
// PERMANENTLY readOnly and layers its own editing on top:
//
//   - typing/Backspace/Delete mutate `text` programmatically (allowed on a
//     readOnly TextInput) and report through `edited()`;
//   - paste runs a BOUNDED, fail-closed wl-paste: text/plain MIME only, 1 s
//     timeout, streamed byte cap that kills the helper mid-stream;
//   - navigation/selection/copy keep the native readOnly behavior.
//
// Accepted tradeoffs: no IME preedit/dead keys, no native cut, no multi-line
// paste (embedded newlines paste as spaces).
//
// Consumers bind `value` (never written by the field) and write their model
// from `edited(value)`; the value to text sync re-asserts the display on
// external model changes, which keeps declarative `value:` bindings alive.
TextField {
  id: root

  // The QTBUG-149610 hook arms on readOnly: false only. Never bind, never
  // clear: this is the whole reason the type exists.
  readOnly: true

  // Theme plumbing, mirroring qs.Ui.TextField so this field really is a
  // drop-in: `foreground` paints the text, `accent` tints the selection. A QML
  // assignment to a property the type does not declare is a COMPILE error that
  // takes the whole panel down, and the omarchy shell swallows the load error,
  // so the panel just never appears. Keep this list in sync with what the
  // panel assigns.
  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent

  color: root.foreground
  selectionColor: Style.selectionFillFor(root.foreground, root.accent)
  selectedTextColor: root.foreground
  placeholderTextColor: Qt.darker(root.foreground, 1.6)

  // Model-facing value. Consumer-owned: bind it; the field only reads it.
  property string value: ""

  // Fired after every key-driven text change, with the new value.
  signal edited(string value)
  // Esc while the field owns the keyboard; the owner routes it (dismiss
  // preview/picker, close panel).
  signal canceled()

  // Digits-only input (the cadence settings fields). Filtering happens
  // inside the readOnly editor so no native editable input is ever created.
  property bool digitsOnly: false

  // Paste guard rails: hard byte cap, one paste in flight at a time.
  property int pasteMaxChars: 4096
  readonly property bool pasteInFlight: pasteProc.running
  // User-facing failure copy for a fail-closed paste (cleared after a short
  // timer or on the next successful paste).
  property string pasteMessage: ""

  Timer {
    id: pasteMessageTimer
    interval: 3000
    repeat: false
    onTriggered: root.pasteMessage = ""
  }

  ToolTip.visible: root.pasteMessage !== ""
  ToolTip.text: root.pasteMessage
  ToolTip.delay: 0
  ToolTip.timeout: -1

  // Tab moves through the panel's focusable controls instead of being
  // swallowed by the readOnly TextInput.
  activeFocusOnTab: true

  Keys.priority: Keys.BeforeItem
  Keys.onPressed: function(event) {
    if (!root.enabled) return
    var mods = event.modifiers
    if (event.key === Qt.Key_Escape) {
      root.canceled()
      event.accepted = true
      return
    }
    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
      root.accepted()
      event.accepted = true
      return
    }
    if (event.key === Qt.Key_Paste
        || ((mods & Qt.ControlModifier) && (mods & Qt.AltModifier) === 0
            && event.key === Qt.Key_V)
        || ((mods & Qt.ShiftModifier) && event.key === Qt.Key_Insert)) {
      _pasteFromClipboard()
      event.accepted = true
      return
    }
    // Focus navigation must never leak into the field as a tab character.
    if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
      var forward = event.key === Qt.Key_Tab
        && (mods & Qt.ShiftModifier) === 0
      var next = root.nextItemInFocusChain(forward)
      if (next && next !== root) {
        next.forceActiveFocus()
        event.accepted = true
      }
      return
    }
    // AltGr/GroupSwitch delivers printable characters through Ctrl+Alt on
    // X11/Wayland. Let those characters through while keeping real
    // shortcuts (Ctrl/Meta/Alt without a printable AltGr character) native.
    var ctrl = (mods & Qt.ControlModifier) !== 0
    var alt = (mods & Qt.AltModifier) !== 0
    var meta = (mods & Qt.MetaModifier) !== 0
    var groupSwitch = (mods & Qt.GroupSwitchModifier) !== 0
    var printable = event.text.length === 1 && event.text.charCodeAt(0) >= 0x20
    // Qt.GroupSwitchModifier is the layout-reported AltGr. On X11/Wayland it
    // can also arrive as Ctrl+Alt; only treat that as AltGr for printable
    // characters that are not plain ASCII alphanumerics, so real Ctrl+Alt
    // shortcuts keep being suppressed.
    var altGrPrintable = (groupSwitch && printable)
      || (ctrl && alt && !meta && printable
          && (event.text.charCodeAt(0) > 0x7f
              || !/[A-Za-z0-9]/.test(event.text)))
    if (altGrPrintable) {
      if (root.digitsOnly && !/[0-9]/.test(event.text)) {
        event.accepted = true
        return
      }
      _replaceSelection(event.text)
      event.accepted = true
      return
    }
    // Other modifier combos keep the native readOnly behavior (arrows,
    // Home/End, Ctrl+A select-all, Ctrl+C copy); real shortcuts are never
    // turned into text.
    if (ctrl || meta || alt) return
    if (event.key === Qt.Key_Backspace) { _backspace(); event.accepted = true; return }
    if (event.key === Qt.Key_Delete) { _deleteForward(); event.accepted = true; return }
    if (event.text.length === 1) {
      if (root.digitsOnly && !/[0-9]/.test(event.text)) {
        event.accepted = true
        return
      }
      _replaceSelection(event.text)
      event.accepted = true
      return
    }
  }

  onValueChanged: {
    // External model change re-asserts the display; the cursor rides to the end
    // because this is a programmatic sync, not typing.
    if (text !== value) {
      text = value
      cursorPosition = text.length
    }
  }
  Component.onCompleted: {
    text = value
    cursorPosition = text.length
  }

  // Re-assert the display from `value` even when the clamped value did not
  // change (e.g. the user typed "03" and commit clamped it to 3).
  function resetToValue(display) {
    var next = display === undefined ? value : String(display)
    text = next
    cursorPosition = text.length
  }

  // ---- key-driven editing (readOnly-safe programmatic writes) -------------

  function _selectionSpan() {
    if (selectionStart < 0 || selectionEnd < 0) {
      var at = Math.max(0, Math.min(cursorPosition, text.length))
      return [at, at]
    }
    return [Math.min(selectionStart, selectionEnd), Math.max(selectionStart, selectionEnd)]
  }

  function _replaceSelection(insert) {
    var span = _selectionSpan()
    var nt = text.substring(0, span[0]) + insert + text.substring(span[1])
    _applyEdit(nt, span[0] + insert.length)
  }

  function _backspace() {
    var span = _selectionSpan()
    if (span[0] !== span[1]) { _replaceSelection(""); return }
    if (span[0] === 0) return
    _applyEdit(text.substring(0, span[0] - 1) + text.substring(span[1]), span[0] - 1)
  }

  function _deleteForward() {
    var span = _selectionSpan()
    if (span[0] !== span[1]) { _replaceSelection(""); return }
    if (span[1] >= text.length) return
    _applyEdit(text.substring(0, span[0]) + text.substring(span[1] + 1), span[0])
  }

  function _applyEdit(nt, nc) {
    if (maximumLength > 0 && nt.length > maximumLength) {
      nt = nt.substring(0, maximumLength)
      nc = Math.min(nc, maximumLength)
    }
    text = nt
    cursorPosition = Math.max(0, Math.min(nc, nt.length))
    deselect()
    edited(text)
  }

  // ---- bounded, fail-closed clipboard paste -------------------------------

  property int _pasteBytes: 0

  function _pasteFailed() {
    root.pasteMessage = "Paste failed — clipboard is empty, not text, or too large."
    pasteMessageTimer.restart()
  }

  function _pasteFromClipboard() {
    if (pasteProc.running) return
    _pasteBytes = 0
    // /usr/bin/timeout bounds the helper to 1 s; --type text/plain fails closed
    // on non-text clipboards, --no-newline avoids the trailing-newline rewrite.
    pasteProc.command = ["/usr/bin/timeout", "1",
                         "/usr/bin/wl-paste", "--no-newline", "--type", "text/plain"]
    pasteProc.running = true
  }

  Process {
    id: pasteProc

    stdout: StdioCollector {
      id: pasteStdout
      waitForEnd: true
      onRead: function(data) {
        // Streamed fail-close: kill the helper the moment the payload exceeds
        // the cap.
        root._pasteBytes += data.length
        if (root._pasteBytes > root.pasteMaxChars) pasteProc.running = false
      }
    }

    onExited: function(exitCode) {
      // Fail closed on every abnormal path: timeout kill, missing helper,
      // non-text clipboard, or a stream we killed at the cap.
      if (exitCode !== 0) { root._pasteFailed(); return }
      if (root._pasteBytes > root.pasteMaxChars) { root._pasteFailed(); return }
      var out = pasteStdout.text
      if (out === "" || out.length > root.pasteMaxChars) { root._pasteFailed(); return }
      // Single-line field: embedded newlines become spaces.
      out = out.replace(/[\r\n]+/g, " ")
      if (root.digitsOnly) {
        out = out.replace(/[^0-9]/g, "")
        if (out === "") { root._pasteFailed(); return }
      }
      root.pasteMessage = ""
      root._replaceSelection(out)
    }
  }

  // ---- right-click context menu ------------------------------------------

  TapHandler {
    acceptedButtons: Qt.RightButton
    onTapped: contextMenu.popup()
  }

  Menu {
    id: contextMenu

    MenuItem {
      text: "Paste"
      enabled: root.enabled
      onTriggered: root._pasteFromClipboard()
    }
    MenuItem {
      text: "Copy"
      enabled: root.selectedText.length > 0
      onTriggered: root.copy()
    }
    MenuItem {
      text: "Cut"
      enabled: root.selectedText.length > 0
      onTriggered: {
        root.copy()
        root._replaceSelection("")
      }
    }
    MenuItem {
      text: "Select All"
      enabled: root.text.length > 0
      onTriggered: root.selectAll()
    }
  }
}
