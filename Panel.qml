import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Ui
import "lib/Model.js" as Model
import "lib/Backend.js" as Backend
import "lib/JobDocs.js" as JobDocs

// Main AppImage manager surface. The plugin declares both "bar-widget" and
// "panel" kinds: this panel is mounted by the shell's panel loader as a
// standalone layer-shell surface; BarWidget.qml is just the bar launcher.
// The qs.Ui.Panel base supplies opened/open()/close()/toggle(); open(payloadJson)
// below extends open() for the summon payload. Every action runs
// backend/main.py through dedicated Process/Timer pairs: a shared short-call
// pair for refresh-style calls, a dedicated pair for the --update --async
// spawn (refresh traffic can never synthetically fail it) and the python
// probe pair. Update runs per row as a detached background job whose
// on-disk job document is the only row state; the background service lives
// in Service.qml — this panel only edits what it runs on.
Panel {
  id: root
  moduleName: "io.github.glasschan.appimage"
  ipcTarget: "io.github.glasschan.appimage"
  // Own IPC handler: extra verbs (refresh, list) ride alongside the
  // standard lifecycle set; the base would install a second handler on the
  // same target if left enabled.
  manageIpc: false

  property var shell: null
  property var manifest: null
  readonly property string homeDir: Quickshell.env("HOME") || ""
  // Cache policy: show the cached list immediately and rescan only when the
  // cache is older than this. Refresh always forces one.
  readonly property int staleAfterMs: 60000
  // Integrating means squashfs extraction + a file copy; give it room.
  readonly property int integrateTimeoutMs: 120000
  // A URL integrate downloads the whole AppImage inside this panel's
  // process — the watchdog must outlast the transfer.
  readonly property int integrateUrlTimeoutMs: 600000
  // Update sweeps walk every configured release source over the network.
  readonly property int checkTimeoutMs: 120000
  // --pick-file: the backend bounds probe + portal dialog + zenity under one
  // 600 s deadline; the watchdog matches it instead of undercutting it, so a
  // slow portal is never reaped while the backend still considers the dialog
  // alive.
  readonly property int pickTimeoutMs: 600000
  // Grace before the post-launch refresh so `ps` can see the new process.
  readonly property int launchSettleMs: 1500
  // Launch failure: execDetached cannot report the AppImage runtime's own
  // death, so the verdict comes from the first listing that STARTED after
  // the click (one already in flight has a pre-spawn ps snapshot). The
  // fuse2 hint rides the banner only when that same listing says "missing".
  // Status notices fade after this long (matching the backend's desktop
  // notification expire time); errors never auto-hide.
  readonly property int statusTimeoutMs: 5000

  // ---- background update jobs ----------------------------------------------
  // Row update state is derived from the backend's on-disk job documents:
  // every open and every poll tick re-reads them, so a reload mid-download
  // re-derives everything from disk and no spinner can outlive its doc.
  readonly property int jobPollMs: 3000
  // jobs.py's path rule; XDG_STATE_HOME defaults to ~/.local/state.
  readonly property string jobsDir: (Quickshell.env("XDG_STATE_HOME")
    || (homeDir + "/.local/state")) + "/io.github.glasschan.appimage/jobs"
  // The panel's OWN Model namespace, handed to the controllers
  // (PanelJobs/PanelUpdates/PanelIntegrate/PanelSourceEditor/PanelPython).
  // A QML *type* instantiated by name gets its own copy of an `.pragma
  // library` script, so a controller writing through its own import lands in
  // a store this panel never reads. Every controller therefore reaches the
  // store THROUGH this reference.
  readonly property var modelApi: Model
  // desktop_id → adopted decision (JobDocs shape); row bindings read
  // jobStates[id]; jobsBusy gates the job polls.
  property var jobStates: ({})
  property bool jobsBusy: false
  // At most one job document is read at a time: a FileView repointed
  // mid-read aborts the old load, so the queue never races on one instance.
  property var jobReadQueue: []
  property string jobReadingId: ""
  // Click grace (per id): a "no document" read within jobStartGraceMs of a
  // job-started reply races the grandchild's FIRST write and must not
  // overwrite the provisional active decision. Past the grace an absent
  // document means the job died before writing anything.
  readonly property int jobStartGraceMs: 10000
  property var jobStartGraces: ({})

  // Force-quit confirm card: Update on a running row opens this card first.
  // The id, name and count are pinned at click time because the refresh that
  // follows may replace the row's model data; nothing is spawned until
  // confirmForceQuit. running_pids 0 means "not known" and the card falls
  // back to its count-free sentence.
  property string forceQuitId: ""
  property string forceQuitName: ""
  property int forceQuitPids: 0

  // "Update all" consent card: the click only OPENS it — the batch spawns
  // after the user accepts, and dismissing starts nothing. The apps are
  // pinned at open time, so a refresh cannot rewrite what is consented to.
  // The accepted id queue lives in Model.state.updateAllQueue and is drained
  // by Service.qml, so it survives this panel unloading.
  property bool updateAllOpen: false
  property var updateAllApps: []
  readonly property var updateAllSummary: Model.updateAllSummary(root.updateAllApps)

  // Launch-integrate prompt: first unintegrated launch offered by the store.
  // Path/name are mirrored from Model.launchOffers() in syncFromModel because
  // the JS store has no property notifications. The offer is never
  // auto-summoned: the panel must already be open to show the card.
  property string launchOfferPath: ""
  property string launchOfferName: ""
  // Bounded --dismiss-launch queue (best effort; session dismissal is
  // already applied in the store). Runs on its own Process/context,
  // independent of the shared backend Process (runCtx) and of panel open
  // state, so closing the panel never drops a pending dismissal.
  property var launchDismissPending: []
  readonly property int launchDismissMaxPending: 20
  property var launchDismissCtx: null

  // Current Backend.run context (null while idle); the Process and Timer
  // signal handlers feed it back into lib/Backend.js.
  property var runCtx: null

  // ---- python3 dependency (authorized install) ------------------------------
  // The probe settles python presence once per open (and every second while
  // an authorized install runs). A confirmed-missing python3 swaps the body
  // for the install card, whose button opens a visible floating terminal
  // running `/usr/bin/omarchy pkg add python` — the terminal (and its sudo
  // prompt) is the authorization; the marker files under XDG_RUNTIME_DIR are
  // its report channel. The presented command is a CONSTANT shell source:
  // the runtime dir the panel holds is validated and travels only as argv
  // data, never inside a shell string.
  property bool pythonStateKnown: false
  property bool pythonMissing: false
  property bool installingPython: false
  // Install-button verify gate: set when the user presses Install and
  // consumed by the next probe result, which alone decides whether the prep
  // step + terminal may start. The verify probe runs with
  // installingPython=false, so stale marker files cannot trigger a terminal.
  property bool installVerifyPending: false
  // Backend.run context for the in-flight probe (null while idle).
  property var probeCtx: null
  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") || ""
  readonly property string pythonFailureMarker: Model.pythonMarkerPaths(runtimeDir).failure
  readonly property string pythonCompleteMarker: Model.pythonMarkerPaths(runtimeDir).complete

  // Mirrored from the shared Model store: a JS library has no property
  // notifications, so a subscription copies state into reactive properties.
  property var items: []
  // Reference of Model.state.items mirrored into `items`; syncFromModel only
  // reassigns (and thus rebuilds every row delegate) when the store publishes a
  // new array.
  property var modelItemsRef: null
  property bool busyList: false
  property bool busyIntegrate: false
  property bool busyPick: false
  property bool busyRemove: false
  property bool busyUpdates: false
  property string lastError: ""
  property string statusText: ""
  property bool statusSticky: false
  property string undoRemoveId: ""
  property var unsubscribe: null
  property var pendingIds: []

  // Integrate picker: Quickshell ships no FileDialog, so the picker is a
  // path field, a Browse button backed by the backend's crash-isolated
  // --pick-file dialog (portal first, zenity fallback), and AppImages
  // found in ~/Downloads and ~/downloads.
  property bool pickerOpen: false
  property string pickerPath: ""

  // Confirm-before-integrate preview: the integrate action first runs the
  // offline --preview-integrate and renders the preview card; Confirm then
  // installs. previewInput pins the exact input the shown document was
  // computed from, so editing the path dismisses the card and Confirm can
  // only install what the user actually saw.
  readonly property int previewTimeoutMs: 10000
  property bool previewOpen: false
  property bool busyPreview: false
  property string previewInput: ""
  property var previewDoc: null

  // Single source of the picker-owning busy state.
  readonly property bool pickerBusy: busyPick || busyIntegrate || busyPreview

  // Drop-to-integrate: the bar widget converts its dropped URIs and hands
  // the usable path over in the summon payload; open() parks it here and
  // tryConsumePendingDrop runs it once the store is idle. This pending pair
  // is transport for a gesture that happened before the panel existed;
  // closing cancels it (onOpenedChanged).
  property string pendingDropPath: ""
  property int pendingDropIgnored: 0

  // desktop_id whose Remove button is armed for the second click.
  property string confirmRemoveId: ""

  // Settings card visibility: opened by the header gear, mutually exclusive
  // with the integrate picker. The cadence working copies and save chain live
  // in PanelSettings.qml.
  property bool settingsOpen: false
  // Session-only window mode: pinned turns the full-screen overlay into a
  // compact floating window sized to the card (never persisted).
  property bool pinned: false

  // Per-app source editor: one editor at a time, keyed by desktop_id. Field
  // values live as strings ("true"/"false" for bools) so the Save argv can
  // pass them straight through as key=value tokens.
  property string sourceEditId: ""
  property string sourceEditName: ""
  property string sourceEditManager: ""
  property var sourceEditValues: ({})
  property bool sourceBusy: false
  // --get-update-source prefill lifecycle (PanelSourceEditor): loading disables
  // Save/fields, failure blocks Save so defaults never overwrite stored config.
  property bool sourceLoading: false
  property bool sourcePrefillFailed: false
  // Static-URL source warning shown to the user while composing a source.
  property string sourceWarning: ""
  // Inline source editor error (save/unset/static refusal), shown in the row.
  property string sourceError: ""
  // Two-click "Remove source" confirmation: holds the editor's desktop_id.
  property string sourceUnsetConfirmId: ""
  // Focus count over EVERY editable text field. PanelKeyCatcher must hand
  // raw keys to whichever field is typing and be blocked while one holds
  // focus: its Keys handler CONSUMES every key it is handed, so an unblocked
  // catcher silently eats typed characters.
  property int textFieldFocusCount: 0
  // Mirrors the manager Dropdown's popupOpen so formEditing keeps blocking
  // the key catcher while the popup (outside this item tree) owns keys.
  property bool sourceDropdownOpen: false

  // Manager choices resolved through the strings table so display names
  // stay central for i18n.
  readonly property var managerOptions: {
    var opts = []
    for (var i = 0; i < Model.MANAGERS.length; i++) {
      var mgr = Model.MANAGERS[i]
      opts.push({ value: mgr.name, label: Model.strings[mgr.labelKey] || mgr.name })
    }
    return opts
  }

  // Emitted by the [Integrate] button and the "i" shortcut.
  signal integrateRequested()
  // Aliases for visual-tree ids the controllers reach (QML ids are
  // lexically scoped to this file, not properties of the object).
  property alias keyCatcherRef: keyCatcher
  property alias pickerCardRef: pickerCard
  property alias listFlickRef: listFlick
  property alias listColRef: listCol
  property alias settingsCtlRef: settingsCtl

  // Domain controllers (one per feature cluster; state stays on root).
  PanelJobs {
    id: jobs
    panel: root
  }
  PanelIntegrate {
    id: integrateCtl
    panel: root
  }
  PanelUpdates {
    id: updatesCtl
    panel: root
  }
  PanelSourceEditor {
    id: sourceEditorCtl
    panel: root
  }
  PanelPython {
    id: pythonCtl
    panel: root
  }
  PanelSettings {
    id: settingsCtl
    panel: root
  }


  readonly property var strings: Model.strings
  readonly property color foreground: Color.popups.text
  readonly property color dim: Util.alpha(foreground, 0.68)
  readonly property color urgent: Color.urgent
  readonly property string fontFamily: Style.font.family
  readonly property real controlHeight: Style.font.icon
    + Style.spacing.controlPaddingY * 2 + Style.normalBorderWidth * 2

  // argv for the backend CLI. Priority: an explicit setting handed to
  // Model.configureBackend(), then python3 + <pluginDir>/backend/main.py
  // from the manifest's source dir, then the canonical install location.
  // The shell strips __sourceDir from third-party manifests, so the manifest
  // hint is usually absent and the PluginRegistry path is the real source.
  readonly property var backendCommand: Model.backendCommandFor(
    manifest, moduleName, homeDir, Model.state.backendCommand)

  readonly property string subtitleText: {
    var parts = []
    var count = items.length
    parts.push(count === 1
      ? strings.itemsOne
      : Model.formatCount(count, strings.itemsMany))
    var running = Model.runningCount()
    if (running > 0) parts.push(Model.formatCount(running, strings.runningCount))
    return parts.join(" · ")
  }

  function shellHost() {
    return shell || null
  }


  function syncFromModel() {
    // The store publishes a new items array only when row-visible data moves
    // (lib/Model.js mirror contract). Reassigning the same array would force
    // the Repeater to destroy and recreate every AppRow (and its inline
    // editor fields) on every status/busy/job tick.
    var nextItems = Model.state.items
    if (nextItems !== modelItemsRef) {
      modelItemsRef = nextItems
      items = nextItems
      // Row delegates are rebuilt: their Loader-held fields are destroyed
      // without delivering activeFocusChanged(false), and a dropdown popup
      // closes with its row. Reset the keyboard guards so the key catcher
      // cannot wedge.
      textFieldFocusCount = 0
      sourceDropdownOpen = false
      if (sourceEditId !== "" && !Model.findItem(sourceEditId)) {
        // Deferred: closeSourceEditor may clear a status through the store,
        // which re-enters syncFromModel while subscribers are iterating.
        Qt.callLater(function() {
          if (root.sourceEditId !== "" && !Model.findItem(root.sourceEditId)) {
            sourceEditorCtl.closeSourceEditor()
          }
        })
      }
    }
    // One snapshot of the operation state: the panel and the service read
    // the same shape, so a second surface can never disagree about who
    // owns a run.
    var ops = Model.snapshot()
    if (busyList !== ops.busy.list) busyList = ops.busy.list
    if (busyIntegrate !== ops.busy.integrate) busyIntegrate = ops.busy.integrate
    if (busyPick !== ops.busy.pick) busyPick = ops.busy.pick
    if (busyRemove !== ops.busy.remove) busyRemove = ops.busy.remove
    if (busyUpdates !== ops.busy.updates) busyUpdates = ops.busy.updates
    var mirrors = {}
    var jobMirrorsChanged = false
    for (var id in Model.state.jobStates) {
      var nextDecision = Model.state.jobStates[id].decision
      mirrors[id] = nextDecision
      var prevDecision = jobStates[id]
      // A provisional active decision adopted by Service.qml's Update-all
      // pump starts a grace window just like a panel-spawned row update, so
      // an early "no document yet" read cannot wipe the spinner before the
      // grandchild's first write lands.
      if (nextDecision && nextDecision.state === "active"
          && (!prevDecision || prevDecision.state !== "active")
          && !jobStartGraces[id]) {
        jobStartGraces[id] = Date.now()
      }
      if (jobStates[id] !== mirrors[id]) jobMirrorsChanged = true
    }
    for (var oldId in jobStates) {
      if (mirrors[oldId] === undefined) {
        jobMirrorsChanged = true
        break
      }
    }
    if (jobMirrorsChanged) jobStates = mirrors
    var anyJob = Model.anyJobActive()
    if (jobsBusy !== anyJob) jobsBusy = anyJob
    if (lastError !== Model.state.lastError) lastError = Model.state.lastError
    if (statusText !== Model.state.status) statusText = Model.state.status
    var nextSticky = Model.state.statusSticky === true
    if (statusSticky !== nextSticky) statusSticky = nextSticky
    var nextPending = Model.pendingUpdateIds()
    var samePending = nextPending.length === pendingIds.length
    if (samePending) {
      for (var p = 0; p < nextPending.length; p++) {
        if (nextPending[p] !== pendingIds[p]) {
          samePending = false
          break
        }
      }
    }
    if (!samePending) pendingIds = nextPending
    // First offered launch, mirrored paired path/name. Only assign on change:
    // the card watches launchOfferPath to move keyboard focus to Not now.
    var offers = Model.launchOffers()
    var firstOffer = offers && offers.length > 0 ? offers[0] : null
    var nextOfferPath = firstOffer ? String(firstOffer.path || "") : ""
    var nextOfferName = firstOffer ? String(firstOffer.name || "") : ""
    if (root.launchOfferPath !== nextOfferPath) root.launchOfferPath = nextOfferPath
    if (root.launchOfferName !== nextOfferName) root.launchOfferName = nextOfferName
    // A bar-widget drop waits here for an idle store (see
    // tryConsumePendingDrop): the sync after the last in-flight call
    // lands is the moment the pending preview can start.
    tryConsumePendingDrop()
  }

  // True while any editor inside the panel should own raw keys instead of
  // the key catcher's shortcuts (see the keyCatcher binding below). The
  // picker and settings fields are Loader-created (see the field templates
  // at the bottom of this file), so guard on the loaded items.
  readonly property bool formEditing: pickerCard.fieldFocused
    || textFieldFocusCount > 0
    || root.sourceDropdownOpen
    || settingsCard.anyFieldFocused

  // ---- lifecycle -----------------------------------------------------------

  function open(payloadJson) {
    Model.setMockMode(false)
    // Panel-open fallback scan trigger: the bar/panel observes this revision
    // and runs its one-shot launch scan on the next open.
    Model.notePanelOpened()
    if (backendCommand.length > 0) Model.configureBackend(backendCommand)
    // Bar-widget drop handoff: the payload carries the file the user
    // dropped on the bar icon (already converted and validated there).
    // Parked, not run: the cache-first refresh below may occupy the shared
    // backend process, and tryConsumePendingDrop waits that out.
    readDropPayload(payloadJson)
    // Mirror the store. Run flags left by a DESTROYED instance were already
    // released in Component.onCompleted — never here, because the shell
    // re-delivers open() to a live panel.
    syncFromModel()
    // Settle the python3 state first: with it missing, refresh() below is
    // a no-op and the install card takes over the body instead.
    probePython()
    // Cache-first: whatever the store holds renders now; a backend rescan
    // only fires when the cache is empty or stale (never blocks the UI —
    // the Process is asynchronous and the watchdog bounds it).
    if (Model.state.items.length === 0
        || Date.now() - Model.state.lastSyncMs > staleAfterMs) {
      refresh()
    }
    // Adopt whatever the on-disk job documents say right now: state
    // comes from disk on EVERY open, so a reload mid-download re-renders
    // the running job (or its interruption) instead of resurrecting an
    // in-memory flag.
    refreshJobStates()
    controller.show()
    Qt.callLater(function() {
      if (!root.opened) return
      // A pending launch prompt owns the keyboard from the first frame: its
      // default action (Not now) takes focus so Enter never integrates.
      if (root.launchOfferPath !== "" && launchPromptCard) {
        launchPromptCard.focusDefaultAction()
        return
      }
      if (keyCatcher) keyCatcher.forceActiveFocus()
    })
    // Idle-store backstop: if nothing was in flight and nothing starts,
    // no syncFromModel fires after the one above — consume the pending
    // drop once more from the event loop (a no-op when already taken).
    Qt.callLater(root.tryConsumePendingDrop)
  }

  // User-initiated close (Escape, outside click): tell the shell so its
  // openPanelIds map stays consistent and the next toggle summons again.
  // Host-initiated close goes straight to root.close(), which only flips
  // the controller.
  function requestClose() {
    var host = shellHost()
    if (host && typeof host.hide === "function") host.hide(moduleName)
    else close()
  }

  // Single Escape route shared by the key catcher and every inline field's
  // cancel signal: launch prompt > force-quit card > update-all card >
  // preview > picker > source editor > settings > close panel. Inline
  // editors dismiss before the panel so Escape/outside-click never destroys
  // work in progress.
  function routeEscape() {
    if (root.launchOfferPath !== "") {
      root.skipLaunchOffer()
      return
    }
    if (root.confirmRemoveId !== "") {
      root.confirmRemoveId = ""
      return
    }
    if (root.forceQuitId !== "") root.dismissForceQuit()
    else if (root.updateAllOpen) root.dismissUpdateAll()
    else if (root.previewOpen) root.dismissPreview()
    else if (root.pickerOpen) root.closePicker()
    else if (root.sourceEditId !== "") root.closeSourceEditor()
    else if (root.settingsOpen) settingsCtl.discardSettings()
    else root.requestClose()
  }

  // Tab traversal rooted at the key catcher. Focusable controls are the
  // panel-owned fields/buttons with activeFocusOnTab (SafeTextField and
  // Button.focusable); when none remain, focus returns to the catcher so
  // Tab is never swallowed without moving anywhere.
  function traverseFocus(direction) {
    var forward = direction >= 0
    var current = root.Window.activeFocusItem
    var origin = (!current || current === keyCatcher) ? keyCatcher : current
    var cursor = origin
    // Skip disabled/hidden entries that still carry activeFocusOnTab.
    for (var i = 0; i < 128; i++) {
      var next = cursor.nextItemInFocusChain(forward)
      if (!next || next === keyCatcher) break
      if (next === origin) break
      if (next.enabled !== false && next.visible !== false) {
        next.forceActiveFocus()
        return
      }
      cursor = next
    }
    // Fallback when the native chain has no entry after the catcher: enter at
    // the header's first (or last) enabled action.
    if (origin === keyCatcher && cardHeader) {
      if (forward && cardHeader.focusFirstAction()) return
      if (!forward) {
        for (var a = 5; a >= 0; a--) {
          if (cardHeader.focusAction(a)) return
        }
      }
    }
    keyCatcher.forceActiveFocus()
  }

  // ---- backend bridge ------------------------------------------------------

  function callBackend(args, options, onDone) {
    // Single flight on the shared Process: a second call started while one
    // is in flight would overwrite runCtx and misroute the first call's
    // output. Fail the newcomer synthetically (same result shape as
    // Backend.handleExit's timeout report) so the caller's normal failure
    // path runs.
    if (runCtx && runCtx.active === true) {
      // A second call is a WAIT, never a failure: the caller's normal
      // failure path would otherwise invent "Backend call failed (list)"
      // and wipe the status line of the run that is still healthy.
      onDone({ ok: false, exitCode: -1, stdout: "", stderr: "", json: null,
               timedOut: false, spawnFailed: false, error: "busy",
               wait: true })
      return
    }
    var ctx = Backend.run(backendProc, backendTimer, backendCommand, args, options || {}, onDone)
    runCtx = ctx && ctx.active ? ctx : null
  }

  // Map a finished Backend.run result onto the store's error/status state.
  // Covers: watchdog timeout, spawn failure (python3 missing), non-JSON
  // stdout, and the backend's own {"result":"error"} documents.
  //
  // `app` is the row this call concerned ({ id, name }) or null: an error
  // about one app must name it, and only that same app's next outcome may
  // replace it.
  function reportFailure(result, what, app, subjectOverride) {
    var subject = app ? app.id
      : (typeof subjectOverride === "string" ? subjectOverride : "")
    var detail = function(message) {
      return app ? Model.appErrorBanner(app.name, message) : message
    }
    // Another operation owns the shared Process: say so quietly and leave
    // whatever status the running operation set exactly as it is — this is
    // a wait, not an outcome.
    if (result.wait === true) {
      Model.setTransientStatus(strings.operationBusy)
      return
    }
    // A watchdog timeout means the backend ran but overran its budget —
    // a different problem from "never ran at all", and blaming python3
    // here sent users hunting for the wrong fix during slow updates.
    if (result.timedOut) {
      Model.setError(detail(strings.timeout), subject)
      return
    }
    if (result.spawnFailed || result.error === "no-backend-command") {
      // A probe-confirmed missing python3 is the install card's job — the
      // banner would only duplicate it. Clear only this action's own error;
      // an unrelated banner stays put.
      if (result.spawnFailed && root.pythonStateKnown && root.pythonMissing) {
        if (subject !== "") Model.noteOutcome(subject)
        return
      }
      Model.setError(strings.backendMissing, subject)
      return
    }
    // A genuine error document (exit != 0) beats stderr for copy quality;
    // garbage stdout parses to null and falls through to the stderr line.
    var doc = Backend.parseJson(result.stdout)
    if (doc && doc.result === "error" && doc.error) {
      // The backend's own message already names the target where it can.
      Model.setError(String(doc.error), subject)
      return
    }
    if (result.stderr !== "" || result.stdout !== "") {
      console.warn("[appimage] " + what + ": "
        + (result.stderr || result.stdout))
      Model.setError(detail(Model.backendFailureCopy()), subject)
      return
    }
    Model.setError(detail(strings.backendFailed + " (" + what + ")"), subject)
  }

  // Map a developer-facing parse diagnostic to user-facing copy. Backend
  // {"result":"error"} documents carry their own user copy and pass through
  // unchanged.
  function friendlyParseError(raw) {
    var text = String(raw || "").trim()
    if (text === "") return strings.backendFailed
    if (text === "Empty backend response"
        || text.indexOf("Backend response") === 0) {
      return strings.backendFailed
    }
    return text
  }

  // Delegating wrappers: the python3 probe/install cluster lives in
  // PanelPython.qml.
  function probePython() { return pythonCtl.probePython() }
  function installPython() { return pythonCtl.installPython() }
  function stopPythonRecovery() { return pythonCtl.stopRecoveryPoll() }

  function refresh() {
    if (Model.snapshot().busy.list) return
    if (Model.state.mockMode) return
    // Probe-confirmed missing python3: every call would just spawn-fail;
    // the install card owns the screen until the user authorizes Python.
    // The card's success path clears pythonMissing before refreshing.
    if (root.pythonStateKnown && root.pythonMissing) return
    if (backendCommand.length === 0) {
      Model.setError(strings.backendMissing, "list")
      return
    }
    var refreshStartedMs = Date.now()
    Model.setBusy("list", true)
    callBackend(["--list-installed", "--json"], null, function(result) {
      Model.setBusy("list", false)
      if (result.ok) {
        var parsed = Model.parseListJson(result.stdout)
        if (parsed.ok) {
          // A listing that settled an armed launch verdict just raised the
          // failure banner; clearing here would erase it before it paints.
          var settled = Model.setItems(
                parsed.items, parsed.runtime, refreshStartedMs)
          // Only a success that clears the list's OWN prior error may clear
          // the banner; errors left by another action stay until dismissed
          // or their own next outcome.
          if (settled !== true) Model.noteOutcome("list")
        } else {
          Model.setError(friendlyParseError(parsed.error), "list")
        }
      } else {
        reportFailure(result, "list", null, "list")
      }
      // The row set may have changed (first-ever open, post-install):
      // adopt the job documents for whatever is installed now.
      refreshJobStates()
    })
  }

  // Launch through the backend's `--exec-with-scale` entry point —
  // [backendCommand..., "--exec-with-scale", image, ...args] — so the
  // panel launch renders at the focused monitor's scale exactly like a
  // launcher click; DESKTOPINTEGRATION=1 comes from the verb itself. The
  // scale tail and the env-prefixed argv come from the backend's ONE
  // launch-command builder (the listing's `launch_scale_argv` /
  // `launch_argv` keys) — the launch assembly is never re-implemented in
  // QML, and no shell ever sees the path: it arrives as a single argv
  // token. The backend has already dropped the desktop field codes the
  // panel cannot fill; the fallback ladder for an older pairing is
  // launch_argv, then the bare path. execDetached fully detaches the
  // child, and the backend hands over with os.execve — the detached pid
  // BECOMES the app — so spawn success says nothing about the AppImage
  // runtime; the settle listing below still judges it.
  function launchArgvFor(item) {
    if (backendCommand.length > 0 && item.launchScaleArgv
        && item.launchScaleArgv.length > 0) {
      return backendCommand.concat(["--exec-with-scale"], item.launchScaleArgv)
    }
    if (item.launchArgv && item.launchArgv.length > 0) return item.launchArgv
    return [item.path]
  }

  function launchItem(item) {
    if (!item || item.path === "") return
    Quickshell.execDetached(launchArgvFor(item))
    Model.markRunning(item.id, true)
    // Only a panel that stays open can judge the launch: its settle timer
    // asks for the listing. The unpinned panel below closes itself on click
    // and takes the timer with it, so arming there would leave a verdict no
    // listing can observe — the next open would then blame a normal quit.
    if (root.pinned) {
      Model.armLaunchVerdict(item.id)
      launchSettleTimer.restart()
    } else {
      root.requestClose()
    }
  }

  // First click arms the inline confirmation, second click runs --remove
  // keyed on the desktop_id (the stable identifier — names can repeat when
  // two versions coexist, CONTRACT.md).
  function requestRemove(item) {
    if (!item) return
    // A row whose detached update job is still downloading/replacing is
    // not removable: the job installs where the AppImage sits, so a
    // removal now would land the new release in a target that is already
    // in the trash. Fail closed here as well as on the buttons (same
    // shape as updateItem's per-app single-flight guard).
    if (root.jobActive(item.id)) return
    if (confirmRemoveId !== item.id) {
      confirmRemoveId = item.id
      return
    }
    confirmRemoveId = ""
    if (Model.snapshot().busy.remove) return
    Model.setBusy("remove", true)
    callBackend(["--remove", item.id, "--yes", "--json"], null, function(result) {
      Model.setBusy("remove", false)
      if (result.ok) {
        var action = Model.parseActionJson(result.stdout)
        if (action.result === "removed") {
          Model.removeById(item.id)
          Model.clearError()
          if (action.restorable === true) {
            root.undoRemoveId = item.id
            Model.setStatus(strings.removedToTrash, true)
          } else {
            root.undoRemoveId = ""
            Model.setStatus(strings.removedToTrash)
          }
        } else {
          root.undoRemoveId = ""
          reportFailure(result, "remove", item)
        }
      } else {
        root.undoRemoveId = ""
        reportFailure(result, "remove", item)
      }
      refresh()
    })
  }

  function undoRemove() {
    if (root.undoRemoveId === "") return
    if (Model.snapshot().busy.remove) return
    var id = root.undoRemoveId
    Model.setBusy("remove", true)
    callBackend(["--undo-remove", id, "--json"], null, function(result) {
      Model.setBusy("remove", false)
      if (result.ok) {
        var action = Model.parseActionJson(result.stdout)
        if (action.result === "restored") {
          root.undoRemoveId = ""
          Model.clearError()
          Model.setStatus(strings.removedUndoDone)
          refresh()
          return
        }
      }
      reportFailure(result, "undo-remove")
    })
  }

  // Run --integrate on the chosen path. Outcome handling per CONTRACT.md:
  // "integrated", "already-integrated" (exit 0, success with different
  // copy) and {"result":"error"}.
  function integratePath(path) {
    var trimmed = String(path || "").trim()
    if (trimmed === "") return
    if (Model.snapshot().busy.integrate) return
    if (backendCommand.length === 0) {
      Model.setError(strings.backendMissing)
      return
    }
    Model.clearError()
    Model.setBusy("integrate", true)
    Model.setStatus(strings.integrateWorking)
    // A GitHub release URL install downloads the whole AppImage first;
    // give it the long transfer budget. Local paths keep the fast extract
    // budget. Only the URL run streams progress documents (the backend's
    // emitter exists for URL targets only), so only it attaches the stdout
    // line reader: each complete line goes through
    // Model.noteIntegrateProgress, which ignores everything that is not a
    // progress document — the result document on the same stream still
    // reaches the outcome handling below through the full stdout text.
    var isUrl = /^https?:\/\//i.test(trimmed)
    var options = {
      timeoutMs: isUrl ? integrateUrlTimeoutMs : integrateTimeoutMs
    }
    if (isUrl) options.onStdoutLine = Model.noteIntegrateProgress
    callBackend(["--integrate", trimmed, "--yes", "--json"],
        options, function(result) {
      Model.setBusy("integrate", false)
      if (result.ok) {
        var action = Model.parseActionJson(result.stdout)
        if (action.result === "integrated") {
          Model.setStatus(Model.formatCount(action.app && action.app.name
            ? action.app.name : trimmed, strings.statusIntegrated))
        } else if (action.result === "already-integrated") {
          Model.setStatus(strings.statusAlreadyIntegrated)
        } else {
          Model.setError(action.error !== ""
            ? friendlyParseError(action.error) : strings.backendFailed)
        }
      } else {
        reportFailure(result, "integrate")
      }
      pickerOpen = false
      pickerPath = ""
      textFieldFocusCount = 0
      refresh()
    })
  }

  // Sweep every configured source. The offline error document arrives as
  // exit 1 + {"result":"error"} and reportFailure below surfaces its own
  // message ("Internet connection not available" and friends).
  function checkUpdates() {
    if (Model.state.mockMode) return
    if (backendCommand.length === 0) {
      Model.setError(strings.backendMissing)
      return
    }
    // Single flight with the background service — a sweep that started in
    // Service.qml wins and this click is a no-op.
    if (!Model.claimUpdateCheck("panel")) return
    Model.clearError()
    Model.setStatus(strings.checkingUpdates)
    callBackend(["--list-updates", "--json"], { timeoutMs: checkTimeoutMs }, function(result) {
      Model.releaseUpdateCheck("panel")
      if (result.ok) {
        var parsed = Model.parseUpdatesJson(result.stdout)
        if (parsed.ok) {
          Model.applyUpdates(parsed.updates)
          Model.setStatus(parsed.updates.length > 0
            ? Model.formatCount(parsed.updates.length, strings.updatesAvailable)
            : strings.updatesNone)
        } else {
          Model.setError(friendlyParseError(parsed.error))
        }
      } else {
        reportFailure(result, "list-updates")
      }
    })
  }

  // Delegating wrappers: the update / force-quit / update-all cluster lives
  // in PanelUpdates.qml.
  function requestUpdate(item) { return updatesCtl.requestUpdate(item) }
  function dismissForceQuit() { return updatesCtl.dismissForceQuit() }
  function confirmForceQuit() { return updatesCtl.confirmForceQuit() }
  function requestUpdateAll() { return updatesCtl.requestUpdateAll() }
  function dismissUpdateAll() { return updatesCtl.dismissUpdateAll() }
  function confirmUpdateAll() { return updatesCtl.confirmUpdateAll() }

  // Delegating wrappers: the background-job cluster lives in PanelJobs.qml.
  function jobActive(id) { return jobs.jobActive(id) }
  function refreshJobStates() { return jobs.refreshJobStates() }
  function queueJobRead(id) { return jobs.queueJobRead(id) }
  function pumpJobReads() { return jobs.pumpJobReads() }
  function jobProgressLabel(id) { return jobs.jobProgressLabel(id) }

  // ---- settings card ----------------------------------------------------------

  function toggleSettings() {
    if (settingsOpen) {
      if (settingsCtl.settingsDirty) {
        Model.setStatus(strings.settingsUnsaved)
        return
      }
      settingsOpen = false
      closeSourceEditor()
      return
    }
    // A browse in flight keeps the picker card (closePicker guards it);
    // opening settings under it would recreate the width/focus fight the
    // cards' mutual exclusion exists to prevent.
    if (Model.snapshot().busy.pick) return
    closePicker()
    settingsOpen = true
    settingsCtl.mirrorEditFields()
    settingsCtl.loadSettingsCard()
  }

  // Delegating wrappers: the per-app source editor lives in
  // PanelSourceEditor.qml.
  function openSourceEditor(item) {
    if (settingsOpen && settingsCtlRef.settingsDirty) {
      Model.setStatus(strings.settingsUnsaved)
      return
    }
    return sourceEditorCtl.openSourceEditor(item)
  }
  function closeSourceEditor() { return sourceEditorCtl.closeSourceEditor() }
  function setSourceValue(key, value) { return sourceEditorCtl.setSourceValue(key, value) }
  function selectSourceManager(value) { return sourceEditorCtl.selectManager(value) }
  function saveSource() { return sourceEditorCtl.saveSource() }
  function unsetSource() { return sourceEditorCtl.unsetSource() }
  function requestSourceUnset() {
    if (sourceEditId === "") return
    if (sourceUnsetConfirmId !== sourceEditId) {
      sourceUnsetConfirmId = sourceEditId
      return
    }
    sourceUnsetConfirmId = ""
    sourceEditorCtl.unsetSource()
  }

  // Delegating wrappers: the picker/preview/drop cluster lives in
  // PanelIntegrate.qml.
  function openPicker() { return integrateCtl.openPicker() }
  function closePicker() { return integrateCtl.closePicker() }
  function requestPreview(path) { return integrateCtl.requestPreview(path) }
  function confirmPreview() { return integrateCtl.confirmPreview() }
  function dismissPreview() { return integrateCtl.dismissPreview() }
  function previewAppLine() { return integrateCtl.previewAppLine() }
  function previewDestinationLine() { return integrateCtl.previewDestinationLine() }
  function browseForFile() { return integrateCtl.browseForFile() }
  function handleDropUris(uris) { return integrateCtl.handleDropUris(uris) }
  function readDropPayload(payloadJson) { return integrateCtl.readDropPayload(payloadJson) }
  function tryConsumePendingDrop() { return integrateCtl.tryConsumePendingDrop() }

  // ---- launch-integrate prompt ---------------------------------------------
  //
  // Modal consent card over the app list. Integrate dismisses the offer and
  // seeds the existing preview flow (nothing installs until Confirm); Not now
  // persists the dismissal through --dismiss-launch; Esc or closing the panel
  // is a session skip only (no backend call, no dismissal marker).
  function confirmLaunchOffer() {
    if (root.launchOfferPath === "") return
    if (integrateCtl.dropBusy()) {
      Model.setStatus(strings.operationBusy)
      return
    }
    var path = root.launchOfferPath
    Model.removeLaunchOffer(path)
    integrateCtl.seedDropPreview(path, 0)
  }

  function skipLaunchOffer() {
    if (root.launchOfferPath === "") return
    Model.removeLaunchOffer(root.launchOfferPath)
    root.focusPanelAfterLaunchPrompt()
  }

  function dismissLaunchOffer() {
    if (root.launchOfferPath === "") return
    var path = root.launchOfferPath
    Model.dismissLaunchOffer(path)
    root.queueLaunchDismiss(path)
    root.pumpLaunchDismissQueue()
    root.focusPanelAfterLaunchPrompt()
  }

  // Best-effort backend persistence of a session dismissal. Runs on its own
  // dedicated Process/context (launchDismissProc), independent of runCtx and
  // of panel open state; every outcome is silent because the store already
  // dropped the offer.
  function queueLaunchDismiss(path) {
    if (path === "") return
    var pending = root.launchDismissPending
    for (var i = 0; i < pending.length; i++) {
      if (pending[i] === path) return
    }
    if (pending.length >= root.launchDismissMaxPending) return
    var next = pending.slice()
    next.push(path)
    root.launchDismissPending = next
  }

  function pumpLaunchDismissQueue() {
    if (root.launchDismissCtx && root.launchDismissCtx.active === true) return
    if (backendCommand.length === 0) {
      root.launchDismissPending = []
      return
    }
    if (root.launchDismissPending.length === 0) return
    var next = root.launchDismissPending.slice()
    var path = next.shift()
    root.launchDismissPending = next
    var ctx = Backend.run(launchDismissProc, launchDismissTimer, backendCommand,
        ["--dismiss-launch", path, "--json"], { timeoutMs: 5000 },
        function(result) {
      root.launchDismissCtx = null
      root.pumpLaunchDismissQueue()
    })
    root.launchDismissCtx = ctx && ctx.active ? ctx : null
  }

  // Return keyboard ownership to the key catcher after the prompt closes
  // (only when no other modal/editor is owning it).
  function focusPanelAfterLaunchPrompt() {
    Qt.callLater(function() {
      if (!root.opened || root.launchOfferPath !== "" || root.formEditing) return
      if (root.forceQuitId !== "" || root.updateAllOpen) return
      if (root.keyCatcherRef) root.keyCatcherRef.forceActiveFocus()
    })
  }

  // In-panel notices (status line and error banner) are VISIT-scoped, not
  // store-scoped (reported 2026-11-20): the store outlives this QML object,
  // so a notice left showing at close was re-mirrored on every reopen.
  // Worse for a status line — its auto-hide timer dies with the panel, so it
  // could never clear itself and came back on every visit. Both are
  // dismissed when the panel closes; the destruction path calls this before
  // it raises its own integrateInterrupted notice, which is deliberately
  // later.
  function dismissNotices() {
    statusTimer.stop()
    root.undoRemoveId = ""
    var snap = Model.snapshot()
    if (snap.status === "" && snap.lastError === "") return
    Model.clearStatus()
    Model.clearError()
  }

  Component.onCompleted: {
    // Release flags a DESTROYED panel instance left behind. Only a fresh
    // instance can run this: closing the panel unloads this whole QML
    // object, which SIGTERMs its backend child (the shell's kill is
    // `running: false`) and so never runs the onDone callback that would
    // have cleared the flag. `lib/Model.js` is engine-wide, so without this
    // the "Integrating…" of a run that died with the last instance is
    // permanent and the busy guard refuses every retry. It must NOT live in
    // open(): the shell re-delivers open() to the live panel (summon, bar
    // drop), and a live panel releasing its own claim lets the service
    // start a second sweep beside it.
    Model.releaseOrphanedRuns()
    syncFromModel()
    unsubscribe = Model.subscribe(syncFromModel)
    probePython()
  }

  Component.onDestruction: {
    // This instance is being destroyed and takes its backend child with it
    // (panel close unloads the object → Process destroyed → python gets
    // SIGTERM). A killed integrate can never write its own outcome, so say
    // so: the next open explains the vanished download instead of showing
    // a stuck spinner. The flags themselves are released by open()'s
    // releaseOrphanedRuns(). Any notice the visit still showed is dropped
    // FIRST, so only the interruption explanation can survive the reload.
    dismissNotices()
    if (Model.snapshot().busy.integrate) {
      Model.setError(strings.integrateInterrupted)
    }
    if (unsubscribe) unsubscribe()
  }

  // Closing the panel (every path — Escape, outside click, host hide, IPC
  // close — ends in `opened` going false) stops the post-timeout recovery
  // poll, and the install timeout itself only starts that poll while the
  // panel is open — so no 15 s probe survives a closed panel for the
  // shell's lifetime. open() re-probes on every open, and a fresh Install
  // press re-arms recovery.
  onOpenedChanged: {
    if (!root.opened) {
      // Closing the panel while the launch prompt is open is a session skip
      // only: never persist a dismissal from a close.
      if (root.launchOfferPath !== "") {
        Model.removeLaunchOffer(root.launchOfferPath)
      }
      stopPythonRecovery()
      // A bar-widget drop not yet consumed dies with the panel: a later
      // open must never surface a stale gesture as a fresh preview card.
      root.pendingDropPath = ""
      root.pendingDropIgnored = 0
      // Same rule for the #27 confirm card: a force-quit decision belongs
      // to the visit that asked for it, never to a later open.
      root.dismissForceQuit()
      // In-panel notices die with the visit: see dismissNotices().
      root.dismissNotices()
      // An armed launch verdict dies with the visit too: after this close
      // no listing can observe the launch, so letting the next open's
      // refresh judge it would raise a false "did not start." banner.
      Model.dropLaunchVerdict()
    }
  }

  Process {
    id: backendProc
    command: []
    stdout: StdioCollector {
      id: backendStdout
      waitForEnd: true
      // streamed producer-side bound (see Backend.feedStream)
      onRead: function(data) { Backend.feedStream(root.runCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: backendStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.runCtx, "stderr", data) }
    }
    // Proof of spawn: separates "python3 missing" (never started) from
    // "ran and failed" in the failure reporting above.
    onStarted: Backend.markStarted(root.runCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.runCtx, exitCode, backendStdout.text, backendStderr.text)
    }
  }

  Timer {
    id: backendTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.runCtx)
  }

  Timer {
    id: launchSettleTimer
    interval: root.launchSettleMs
    repeat: false
    onTriggered: root.refresh()
  }

  // Dedicated --dismiss-launch Process/context: independent of the shared
  // backendProc (runCtx) and of panel open state.
  Process {
    id: launchDismissProc
    command: []
    stdout: StdioCollector {
      id: launchDismissStdout
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.launchDismissCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: launchDismissStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.launchDismissCtx, "stderr", data) }
    }
    onStarted: Backend.markStarted(root.launchDismissCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.launchDismissCtx, exitCode, launchDismissStdout.text, launchDismissStderr.text)
    }
  }

  Timer {
    id: launchDismissTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.launchDismissCtx)
  }

  // Periodic re-list while the panel is open and idle: a row's "● running"
  // flag otherwise goes stale forever if the app is closed outside this panel
  // (explicit Refresh / reopen / post-launch settle are the only other
  // refresh paths). The running binding auto-pauses while any backend
  // operation — including a live background update job — is in flight and
  // resumes after; refresh()'s own busy guard makes a racing trigger a
  // no-op anyway.
  Timer {
    id: runningPollTimer
    interval: 10000
    repeat: true
    running: root.opened && !root.busyList && !root.busyIntegrate && !root.busyRemove
      && !root.busyUpdates && !root.busyPick && !root.jobsBusy
      && !settingsCtl.settingsBusy && !root.sourceBusy
    onTriggered: root.refresh()
  }

  // Status notices only: clears the accent banner after statusTimeoutMs.
  // Errors bypass this timer entirely (see onStatusTextChanged below) and
  // stay until the Dismiss button.
  Timer {
    id: statusTimer
    interval: root.statusTimeoutMs
    repeat: false
    onTriggered: Model.clearStatus()
  }

  IpcHandler {
    target: root.moduleName

    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): string { root.refresh(); return "ok" }
    function list(): string { return JSON.stringify(Model.state.items) }
  }

  PanelWindow {
    id: window
    visible: root.opened
    anchors {
      top: !root.pinned
      bottom: !root.pinned
      left: !root.pinned
      right: !root.pinned
    }
    // Pinned: drop the screen anchors and size the layer surface to the
    // card plus a margin; unpinned the anchors win and the implicit sizes
    // below are inert (ProxyWindowBase consumes implicit size on
    // layer-shell windows — `width`/`height` are deprecated there).
    implicitWidth: root.pinned ? card.width + Style.gapsOut * 2 : 0
    implicitHeight: root.pinned ? card.height + Style.gapsOut * 2 : 0
    color: "transparent"
    exclusionMode: ExclusionMode.Ignore

    WlrLayershell.namespace: "io.github.glasschan.appimage"
    WlrLayershell.layer: WlrLayer.Overlay
    // Exclusive while the overlay is open so Escape/`r`/`i`/`u` always work;
    // pinned keeps OnDemand so the browser keeps typing until clicked.
    WlrLayershell.keyboardFocus: root.opened
      ? (root.pinned ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.Exclusive)
      : WlrKeyboardFocus.None

    // Theme-derived scrim over the desktop behind the card.
    Rectangle {
      anchors.fill: parent
      visible: !root.pinned
      color: Util.alpha(Color.background, 0.45)
    }

    MouseArea {
      anchors.fill: parent
      visible: !root.pinned
      acceptedButtons: Qt.AllButtons
      onClicked: root.routeEscape()
    }

    BorderSurface {
      id: card
      anchors.centerIn: parent
      // Pinned the window sizes to the card, so the cap must fall back to
      // the screen; unpinned the window fills the screen and sizes as before.
      width: Math.min(Style.space(440), root.pinned
        ? (window.screen ? window.screen.width : 1920) - Style.gapsOut * 2
        : window.width - Style.gapsOut * 2)
      height: Math.min(
        contentCol.implicitHeight + card.contentTopInset + card.contentBottomInset,
        root.pinned
          ? (window.screen ? window.screen.height : 1080) - Style.gapsOut * 2
          : window.height - Style.gapsOut * 2)
      color: Color.popups.background
      borderSpec: Border.surfaceSpec("popups", "border", Color.popups.border, Math.max(1, Style.space(2)))
      radius: Style.cornerRadius
      padding: Style.spacing.popupPadding

      // Swallow clicks on the card so they don't reach the dismissal
      // MouseArea behind it.
      MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
        onClicked: {}
      }

      PanelKeyCatcher {
        id: keyCatcher
        anchors.fill: parent
        anchors.margins: card.padding
        // Inline editors need raw keys while they hold focus (same pattern
        // as the weather panel's inline editor): the picker's path field,
        // the source editor's dynamic fields (tracked by focus count —
        // moving between them fires leave/gain out of order), the settings
        // cadence fields, and the per-row manager dropdown's popup —
        // root.sourceDropdownOpen mirrors its popupOpen because the popup
        // list is not in this panel's item tree.
        blocked: root.formEditing
        // Shared Escape order: force-quit card > update-all card > preview >
        // picker > close panel.
        onCloseRequested: root.routeEscape()
        // Tab traversal: never swallow Tab without moving focus.
        onTabRequested: function(direction) { root.traverseFocus(direction) }
        // Enter on the catcher confirms the shown preview (while the path
        // field holds focus, its own Enter reaches requestPreview through
        // SafeTextField.accepted instead). Confirm on the force-quit card
        // wins over a preview: that card is the later, blocking decision.
        // The "Update all" card is blocking in the same way: Enter starts
        // the batch the card names. Disabled consent confirmations refuse
        // without dismissing the card.
        onActivateRequested: {
          if (root.launchOfferPath !== "") {
            // The launch prompt is blocking: Enter must never confirm
            // Integrate or fall through to another card. Park focus on its
            // default Not now action instead.
            if (launchPromptCard) launchPromptCard.focusDefaultAction()
            return
          }
          if (root.forceQuitId !== "") {
            // Same predicate as ForceQuitCard's confirm button.
            if (root.jobActive(root.forceQuitId)) {
              Model.setTransientStatus(root.strings.operationBusy)
              return
            }
            root.confirmForceQuit()
          } else if (root.updateAllOpen) {
            // Same predicate as UpdateAllCard's confirmEnabled binding.
            if (root.pendingIds.length === 0) {
              Model.setTransientStatus(root.strings.operationBusy)
              return
            }
            root.confirmUpdateAll()
          } else if (root.previewOpen) {
            root.confirmPreview()
          }
        }
        onTextKey: function(t) {
          // Behind the confirm card the single-letter shortcuts would fire
          // blind actions (refresh/integrate/checks); the preview owns the
          // keyboard from the moment its call starts until it is confirmed
          // or dismissed (a refresh racing the fetch would only earn the
          // shared-process "busy" banner). The force-quit card is modal in
          // the same way while it asks — and so is the "Update all" card.
          if (root.launchOfferPath !== "" || root.forceQuitId !== ""
              || root.updateAllOpen || root.previewOpen || root.busyPreview) return
          if (t === "r" || t === "R") root.refresh()
          else if (t === "i" || t === "I") root.integrateRequested()
          else if (t === "u" || t === "U") root.checkUpdates()
        }

        Column {
          id: contentCol
          width: parent.width
          spacing: Style.spacing.md

          // ---- Header: title, counts, actions --------------------------
          CardHeader {
            id: cardHeader
            pickerOpen: root.pickerOpen
            busyList: root.busyList
            busyUpdates: root.busyUpdates
            pendingIds: root.pendingIds
            pinned: root.pinned
            subtitleText: root.subtitleText
            strings: root.strings
            foreground: root.foreground
            dim: root.dim
            fontFamily: root.fontFamily
            controlHeight: root.controlHeight
            onIntegrateClicked: {
              if (root.pickerOpen) root.closePicker()
              else root.integrateRequested()
            }
            onRefreshClicked: root.refresh()
            onCheckUpdatesClicked: root.checkUpdates()
            onUpdateAllClicked: root.requestUpdateAll()
            onPinToggled: root.pinned = !root.pinned
            onSettingsClicked: root.toggleSettings()
          }

          PanelSeparator { foreground: root.foreground }

          // ---- Error / status area -------------------------------------
          BorderSurface {
            id: noticeBanner
            width: parent.width
            visible: root.lastError !== "" || root.statusText !== "" || root.undoRemoveId !== ""
            implicitHeight: visible ? noticeRow.implicitHeight + Style.spacing.sm * 2 : 0
            color: Util.alpha(root.lastError !== "" ? root.urgent : Color.accent, 0.10)
            borderSpec: Border.flat(Util.alpha(root.lastError !== "" ? root.urgent : Color.accent, 0.55), Math.max(1, Style.normalBorderWidth))
            radius: Style.cornerRadius

            Row {
              id: noticeRow
              anchors.left: parent.left
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              anchors.leftMargin: Style.spacing.sm
              anchors.rightMargin: Style.spacing.sm
              spacing: Style.spacing.sm

              Text {
                text: root.lastError !== ""
                  ? root.lastError
                  : (root.statusText !== ""
                    ? root.statusText
                    : (root.undoRemoveId !== "" ? root.strings.removedToTrash : ""))
                textFormat: Text.PlainText
                color: root.lastError !== "" ? root.urgent : Color.accent
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
                wrapMode: Text.WordWrap
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width - dismissButton.width - Style.spacing.sm
                  - (undoButton.visible ? undoButton.width + Style.spacing.sm : 0)
              }

              Button {
                id: undoButton
                visible: root.undoRemoveId !== "" && root.lastError === ""
                text: root.strings.undo
                focusable: true
                anchors.verticalCenter: parent.verticalCenter
                foreground: root.foreground
                accent: Color.accent
                fontFamily: root.fontFamily
                fontSize: Style.font.caption
                implicitHeight: root.controlHeight
                Accessible.name: root.strings.undo
                onClicked: root.undoRemove()
              }

              Button {
                id: dismissButton
                text: root.strings.dismiss
                focusable: true
                anchors.verticalCenter: parent.verticalCenter
                foreground: root.foreground
                accent: Color.accent
                fontFamily: root.fontFamily
                fontSize: Style.font.caption
                implicitHeight: root.controlHeight
                Accessible.name: root.strings.dismiss
                onClicked: {
                  root.undoRemoveId = ""
                  Model.clearError()
                  Model.clearStatus()
                }
              }
            }
          }

          // ---- Python dependency card (authorized install) ----------------
          PythonDependencyCard {
            id: pythonCard
            pythonVisible: root.pythonStateKnown && root.pythonMissing
            installingPython: root.installingPython
            strings: root.strings
            foreground: root.foreground
            dim: root.dim
            fontFamily: root.fontFamily
            controlHeight: root.controlHeight
            onInstallRequested: root.installPython()
          }

          // ---- Integrate picker -------------------------------------------
          IntegratePicker {
            id: pickerCard
            pickerOpen: root.pickerOpen
            pickerPath: root.pickerPath
            busyPick: root.busyPick
            busyIntegrate: root.busyIntegrate
            busyPreview: root.busyPreview
            previewOpen: root.previewOpen
            previewDoc: root.previewDoc
            pickerBusy: root.pickerBusy
            previewAppLine: root.previewAppLine()
            previewDestinationLine: root.previewDestinationLine()
            strings: root.strings
            foreground: root.foreground
            dim: root.dim
            urgent: root.urgent
            fontFamily: root.fontFamily
            controlHeight: root.controlHeight
            homeDir: root.homeDir
            onPathEdited: function(v) {
              root.pickerPath = v
              // A preview computed for the old text is stale the moment
              // the path changes: drop it so Confirm can never install
              // anything other than what is on screen (same-trimmed edits
              // keep it).
              if (root.previewOpen && v.trim() !== root.previewInput) {
                root.dismissPreview()
              }
            }
            onPreviewRequested: root.requestPreview(root.pickerPath)
            onBrowseClicked: root.browseForFile()
            onGoClicked: root.previewOpen
              ? root.confirmPreview() : root.requestPreview(root.pickerPath)
            onQuickPicked: function(path) {
              root.pickerPath = path
              root.requestPreview(path)
            }
            onPreviewConfirmed: root.confirmPreview()
            onPreviewDismissed: root.dismissPreview()
            onCancelRequested: root.routeEscape()
            onFieldFocusChanged: function(delta) {
              root.textFieldFocusCount = delta > 0
                ? root.textFieldFocusCount + delta
                : Math.max(0, root.textFieldFocusCount + delta)
            }
          }

          // ---- Settings card (cadence only — per-app sources are on each row) ----
          SettingsCard {
            id: settingsCard
            settingsOpen: root.settingsOpen
            settingsBusy: settingsCtl.settingsBusy
            editEnabled: settingsCtl.editEnabled
            editInterval: settingsCtl.editInterval
            editDelay: settingsCtl.editDelay
            dirty: settingsCtl.settingsDirty
            strings: root.strings
            foreground: root.foreground
            dim: root.dim
            fontFamily: root.fontFamily
            controlHeight: root.controlHeight
            onEnableToggled: settingsCtl.editEnabled = !settingsCtl.editEnabled
            onIntervalModified: function(value) { settingsCtl.editInterval = value }
            onDelayModified: function(value) { settingsCtl.editDelay = value }
            onSaveRequested: settingsCtl.saveSettings()
            onCancelRequested: root.routeEscape()
          }

          // ---- Body: loading / list / empty ------------------------------
          // The install card replaces the whole body while python3 is
          // confirmed missing — a list of nothing is noise next to it.
          Item {
            id: body
            visible: !(root.pythonStateKnown && root.pythonMissing)
            width: parent.width
            implicitHeight: root.items.length === 0
              ? (root.busyList ? Style.space(110) : emptyCol.implicitHeight)
              : Math.min(listCol.implicitHeight, Style.space(320))

            Column {
              id: emptyCol
              visible: root.items.length === 0 && !root.busyList
              anchors.centerIn: parent
              width: parent.width
              spacing: Style.spacing.sm

              ThemeIcon {
                name: "cube-unfolded"
                size: Style.font.displayLarge * 1.5
                strokeWidth: 1.5
                color: root.dim
                anchors.horizontalCenter: parent.horizontalCenter
              }

              Text {
                text: root.strings.emptyTitle
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
                font.bold: true
                anchors.horizontalCenter: parent.horizontalCenter
              }

              Text {
                text: root.strings.emptyHint
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.bodySmall
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
                width: parent.width
              }
            }

            Text {
              visible: root.busyList && root.items.length === 0
              anchors.centerIn: parent
              text: root.strings.loading
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
            }

            Flickable {
              id: listFlick
              visible: root.items.length > 0
              anchors.fill: parent
              contentWidth: width
              contentHeight: listCol.implicitHeight
              clip: true
              boundsBehavior: Flickable.StopAtBounds
              interactive: contentHeight > height
              opacity: root.busyList ? 0.5 : 1

              Column {
                id: listCol
                width: listFlick.width
                spacing: Style.spacing.xs

                Repeater {
                  model: root.items

                  AppRow {
                    // Explicit assignment, never a `required` property:
                    // this Qt does not auto-initialize required delegate
                    // properties, so every row fails to instantiate
                    // without it.
                    modelData: root.items[index]
                    jobActive: root.jobActive(modelData.id)
                    progressLabel: root.jobProgressLabel(modelData.id)
                    confirmRemoveId: root.confirmRemoveId
                    busyRemove: root.busyRemove
                    sourceEditId: root.sourceEditId
                    sourceEditName: root.sourceEditName
                    sourceEditManager: root.sourceEditManager
                    sourceEditValues: root.sourceEditValues
                    sourceBusy: root.sourceBusy
                    sourceLoading: root.sourceLoading
                    sourcePrefillFailed: root.sourcePrefillFailed
                    sourceWarning: root.sourceWarning
                    sourceError: root.sourceError
                    sourceUnsetArmed: root.sourceEditId !== ""
                      && root.sourceUnsetConfirmId === root.sourceEditId
                    managerOptions: root.managerOptions
                    strings: root.strings
                    foreground: root.foreground
                    dim: root.dim
                    urgent: root.urgent
                    fontFamily: root.fontFamily
                    controlHeight: root.controlHeight
                    onLaunchRequested: root.launchItem(modelData)
                    onUpdateRequested: root.requestUpdate(modelData)
                    onRemoveRequested: root.requestRemove(modelData)
                    onRemoveCancelRequested: root.confirmRemoveId = ""
                    onSourceEditRequested: root.openSourceEditor(modelData)
                    onSourceSaveRequested: root.saveSource()
                    onSourceUnsetRequested: root.requestSourceUnset()
                    onSourceCancelRequested: root.routeEscape()
                    onSourceValueChanged: function(key, value) {
                      root.setSourceValue(key, value)
                    }
                    onManagerSelected: function(value) {
                      root.selectSourceManager(value)
                    }
                    onPopupOpenChanged: function(open) {
                      root.sourceDropdownOpen = open
                    }
                    onFieldFocusChanged: function(delta) {
                      root.textFieldFocusCount = delta > 0
                        ? root.textFieldFocusCount + delta
                        : Math.max(0, root.textFieldFocusCount + delta)
                    }
                  }
                }
              }
            }

            Rectangle {
              id: listScrollThumb
              visible: listFlick.contentHeight > listFlick.height
              width: Style.space(4)
              radius: width / 2
              color: Util.alpha(root.foreground, 0.35)
              anchors.right: parent.right
              height: visible
                ? Math.max(Style.space(24),
                    listFlick.height * listFlick.height / listFlick.contentHeight)
                : 0
              y: {
                if (!visible) return 0
                var maxScroll = listFlick.contentHeight - listFlick.height
                if (maxScroll <= 0) return 0
                return (listFlick.height - height)
                  * (listFlick.contentY / maxScroll)
              }
            }
          }

          // ---- Footer shortcut hint --------------------------------------
          Text {
            visible: root.items.length > 0
            width: parent.width
            text: root.strings.shortcutsHint
            textFormat: Text.PlainText
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            horizontalAlignment: Text.AlignHCenter
          }
        }
      }

      // ---- Modal overlay: force-quit and Update-all consent cards -------
      Rectangle {
        id: modalScrim
        anchors.fill: parent
        visible: root.forceQuitId !== "" || root.updateAllOpen
          || root.launchOfferPath !== ""
        color: Util.alpha(Color.background, 0.55)

        MouseArea {
          anchors.fill: parent
          acceptedButtons: Qt.AllButtons
          onClicked: {}
        }

        Column {
          id: modalCol
          anchors.centerIn: parent
          width: Math.min(parent.width - card.padding * 2, Style.space(420))
          spacing: Style.spacing.md

          ForceQuitCard {
            id: forceQuitCard
            forceQuitId: root.forceQuitId
            forceQuitName: root.forceQuitName
            forceQuitPids: root.forceQuitPids
            jobActive: root.jobActive(root.forceQuitId)
            strings: root.strings
            foreground: root.foreground
            dim: root.dim
            urgent: root.urgent
            fontFamily: root.fontFamily
            controlHeight: root.controlHeight
            onConfirmed: root.confirmForceQuit()
            onDismissed: root.dismissForceQuit()
          }

          UpdateAllCard {
            id: updateAllCard
            updateAllOpen: root.updateAllOpen
            appsLine: root.updateAllSummary.appsLine
            processLine: root.updateAllSummary.processLine
            appCount: root.updateAllSummary.appCount
            moreCount: root.updateAllSummary.moreCount
            confirmEnabled: root.pendingIds.length > 0
            strings: root.strings
            foreground: root.foreground
            dim: root.dim
            urgent: root.urgent
            fontFamily: root.fontFamily
            controlHeight: root.controlHeight
            onConfirmed: root.confirmUpdateAll()
            onDismissed: root.dismissUpdateAll()
          }

          LaunchPromptCard {
            id: launchPromptCard
            open: root.launchOfferPath !== ""
            appName: root.launchOfferName
            appPath: root.launchOfferPath
            strings: root.strings
            foreground: root.foreground
            dim: root.dim
            fontFamily: root.fontFamily
            controlHeight: root.controlHeight
            onConfirmed: root.confirmLaunchOffer()
            onDismissed: root.dismissLaunchOffer()
          }
        }
      }
    }

    // ---- drop-to-integrate: the whole window is a drop target ----------
    // Dropping an AppImage opens the picker seeded with the file and
    // straight into the preview flow (handleDropUris — never an install).
    // keys restricts the target to real file drags (text/uri-list), so a
    // dragged web address never even lights the affordance — URL-text
    // drops are out of scope by the spec. The veil + chip below are the
    // hover affordance; theme-derived like every other surface here.
    DropArea {
      id: panelDropArea
      anchors.fill: parent
      enabled: root.opened
      keys: ["text/uri-list"]
      onDropped: function(drop) {
        root.handleDropUris(drop.hasUrls ? drop.urls : [])
      }
    }

    Rectangle {
      anchors.fill: parent
      visible: panelDropArea.containsDrag
      color: Util.alpha(Color.accent, 0.10)

      BorderSurface {
        anchors.centerIn: parent
        implicitWidth: dropChipRow.implicitWidth + Style.spacing.md * 2
        implicitHeight: dropChipRow.implicitHeight + Style.spacing.sm * 2
        color: Color.popups.background
        borderSpec: Border.flat(Color.accent, Math.max(1, Style.normalBorderWidth))
        radius: Style.cornerRadius

        Row {
          id: dropChipRow
          anchors.centerIn: parent
          spacing: Style.spacing.xs

          ThemeIcon {
            name: "cube-unfolded"
            size: Style.font.icon
            strokeWidth: 1.75
            color: Color.accent
            anchors.verticalCenter: parent.verticalCenter
          }

          Text {
            text: root.strings.dropHint
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: true
            anchors.verticalCenter: parent.verticalCenter
          }
        }
      }
    }
  }


  onIntegrateRequested: openPicker()

  // Prompt appearing while the panel is already open (e.g. a scan result or
  // removing the first offer promotes the next): move focus to Not now.
  onLaunchOfferPathChanged: {
    if (root.launchOfferPath === "") return
    Qt.callLater(function() {
      if (root.launchOfferPath !== "" && launchPromptCard) {
        launchPromptCard.focusDefaultAction()
      }
    })
  }

  // JS-library state carries no property notifications, so statusText is
  // mirrored by syncFromModel — this observer is the panel's one hook on
  // it. A fresh status (with no error showing) arms the auto-hide window;
  // the status emptying again or an error taking over the banner stops it.
  // Re-evaluated on lastError changes too: clearing an error while a status
  // was already showing must arm the timer again instead of sticking.
  function syncStatusTimer() {
    if (root.statusText !== "" && root.lastError === ""
        && !root.statusSticky) statusTimer.restart()
    else statusTimer.stop()
  }
  onStatusTextChanged: root.syncStatusTimer()
  onLastErrorChanged: root.syncStatusTimer()
  onStatusStickyChanged: root.syncStatusTimer()
}
