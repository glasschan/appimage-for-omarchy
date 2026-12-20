import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui
import "lib/Model.js" as Model
import "lib/Backend.js" as Backend

// Bar entry for the AppImage plugin: a tabler cube-unfolded icon plus the
// installed count, with an urgent tint once updates are pending. Dropping an
// AppImage here summons the panel seeded with the file and straight into the
// preview flow; a drop never installs.
//
// This plugin declares both "bar-widget" and "panel" kinds, so the panel is
// owned by the shell's panel loader rather than hosted inside this widget. The
// lifecycle members below keep the bar's widget shape contract.
BarWidget {
  id: root
  moduleName: "io.github.glasschan.appimage"

  // Mirrored from the shared Model store; Model has no property-change
  // notifications (it is a plain JS library), so a subscription copies the
  // counts into reactive properties whenever the store changes.
  property int installedCount: 0
  property int updateCount: 0
  property int launchOfferCount: 0
  property var unsubscribe: null

  // Current Backend.run context for the one-shot startup sync (null while
  // idle).
  property var syncCtx: null

  property bool popoutSwitchClosing: false

  // Drop affordance: while a file drag hovers the widget, the icon and count
  // tint with the theme accent.
  readonly property bool dropHover: barDropArea.containsDrag

  // Badge urgency follows the theme's urgent color; nothing is hardcoded.
  readonly property color badgeColor: updateCount > 0 && bar && bar.urgent
    ? bar.urgent
    : (bar ? bar.barForeground : Color.foreground)

  // The tint the icon and the count share, so the two can never drift. A
  // hovering drag wins over badge urgency.
  readonly property color effectiveDropColor: dropHover ? Color.accent
    : (button.active && button.useActiveColor ? button.activeColor : button.foreground)

  // The bar host injects no manifest, so the shared Model policy falls back
  // to the canonical third-party plugin install location at login. The panel
  // later reconfigures the store from its injected manifest.__sourceDir,
  // which is authoritative; this only seeds the badge count early.
  readonly property string homeDir: Quickshell.env("HOME") || ""

  function shellHost() {
    return bar && bar.shell ? bar.shell : null
  }

  function syncFromModel() {
    installedCount = Model.installedCount()
    updateCount = Model.updateCount()
    launchOfferCount = Model.launchOfferCount()
  }

  // ---- panel lifecycle forwarding (to the shell's panel loader) ----------

  readonly property bool opened: {
    var host = shellHost()
    return host && typeof host.isPluginOpen === "function"
      ? host.isPluginOpen(moduleName) === true
      : false
  }

  function open() {
    var host = shellHost()
    if (host) host.summon(moduleName, "{}")
  }

  function close() {
    var host = shellHost()
    if (host) host.hide(moduleName)
  }

  function togglePanel() {
    var host = shellHost()
    if (host) host.toggle(moduleName, "{}")
  }

  // The bar prefers this over plain close() when swapping popouts; the flag
  // mirrors Ui.Panel's contract for whoever reads it back off us.
  function closeForPopoutSwitch() {
    popoutSwitchClosing = true
    close()
    Qt.callLater(function() { root.popoutSwitchClosing = false })
  }

  // ---- one-shot startup sync -----------------------------------------------
  //
  // A bar surface exists per monitor but a single backend probe at login is
  // enough (claimStartupSync is engine-wide). Failures are silent here: the
  // panel's refresh owns error reporting, and a dev checkout that is not
  // installed under ~/.config/omarchy/plugins must not raise alarms.

  function startupSync() {
    if (!Model.claimStartupSync()) return
    var command = Model.backendCommandFor(
      null, moduleName, homeDir, Model.state.backendCommand)
    if (command.length === 0) return
    var ctx = Backend.run(syncProc, syncTimer, command,
      ["--list-installed", "--json"], {}, function(result) {
        if (result.ok) {
          var parsed = Model.parseListJson(result.stdout)
          // The runtime verdict (fuse2 probe) rides every listing.
          if (parsed.ok) Model.setItems(parsed.items, parsed.runtime)
        }
      })
    syncCtx = ctx && ctx.active ? ctx : null
  }

  Component.onCompleted: {
    syncFromModel()
    unsubscribe = Model.subscribe(syncFromModel)
    startupSync()
  }

  Component.onDestruction: {
    if (unsubscribe) unsubscribe()
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    // The tabler icon and the count render in barContent below, so the built-in
    // text label is off; the width follows that row with the same margins
    // WidgetButton would give a label.
    text: ""
    labelVisible: false
    hasVisualContent: true
    implicitWidth: Math.max(12, barContent.implicitWidth + button.scaledHorizontalMargin * 2)
    // WidgetButton paints `active` in bar.urgent: the "updates pending" badge.
    active: root.updateCount > 0
    useActiveColor: root.updateCount > 0
    horizontalMargin: 8.5
    // The actionable number (pending updates) wins over the installed count.
    tooltipText: root.updateCount > 0
      ? Model.formatCount(root.updateCount, Model.strings.updatesAvailable)
      : (root.launchOfferCount > 0
        ? Model.strings.barTooltipLaunch
        : (root.installedCount > 0
          ? Model.formatCount(root.installedCount, Model.strings.barTooltipCount)
          : Model.strings.barTooltip))

    Row {
      id: barContent
      anchors.centerIn: parent
      spacing: Style.spacing.xs

      ThemeIcon {
        name: "cube-unfolded"
        size: Style.bar.iconCanvas
        strokeWidth: 1.75
        color: root.effectiveDropColor
        anchors.verticalCenter: parent.verticalCenter
      }

      Rectangle {
        visible: root.launchOfferCount > 0
        width: 6
        height: 6
        radius: 3
        color: Color.accent
        anchors.verticalCenter: parent.verticalCenter
      }

      Text {
        visible: root.installedCount > 0
        text: root.installedCount
        color: root.effectiveDropColor
        font.family: root.bar && root.bar.fontFamily ? root.bar.fontFamily : Style.font.family
        font.pixelSize: Style.font.body
        renderType: Text.NativeRendering
        anchors.verticalCenter: parent.verticalCenter
      }
    }

    onPressed: function(buttonCode) {
      root.togglePanel()
    }
  }

  // ---- drop-to-integrate ----------------------------------------------------
  //
  // A file dropped on the bar icon opens the integrate picker with the file
  // prefilled and straight into the preview flow. The URIs are converted and
  // validated HERE through Model.dropUriToPath (pure): only a usable .AppImage
  // path is handed on, riding the summon payload ({drop_path, drop_ignored}).
  // keys restricts the target to real file drags (text/uri-list).
  DropArea {
    id: barDropArea
    anchors.fill: parent
    keys: ["text/uri-list"]
    onDropped: function(drop) {
      var conv = Model.dropUriToPath(drop.hasUrls ? drop.urls : [])
      if (!conv.ok) return
      var payload = { drop_path: conv.path }
      if (conv.ignored > 0) payload.drop_ignored = conv.ignored
      var host = root.shellHost()
      if (host) host.summon(root.moduleName, JSON.stringify(payload))
    }
  }

  Process {
    id: syncProc
    command: []
    stdout: StdioCollector {
      id: syncStdout
      waitForEnd: true
      // streamed producer-side bound (see Backend.feedStream)
      onRead: function(data) { Backend.feedStream(root.syncCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: syncStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.syncCtx, "stderr", data) }
    }
    onStarted: Backend.markStarted(root.syncCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.syncCtx, exitCode, syncStdout.text, syncStderr.text)
    }
  }

  Timer {
    id: syncTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.syncCtx)
  }
}
