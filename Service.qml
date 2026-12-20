import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "lib/Model.js" as Model
import "lib/Backend.js" as Backend
import "lib/JobDocs.js" as JobDocs

// Background update checker. The plugin declares the "service" kind, so the
// shell instantiates this once at startup and destroys it when the plugin is
// disabled; nothing here is per-monitor.
//
// A single repeat:false Timer arms each --fetch-updates, and every fetch
// completion rearms exactly once (see fetch()). Results go through
// Model.applyUpdates so the bar badge updates engine-wide. Failures are
// silent: the panel owns user-facing errors.
//
// Job adoption (lib/JobDocs.js) runs after the next check is armed, so it can
// never delay the sweep.
Item {
  id: root

  // Injected by the shell's service loader.
  property var shell: null
  property var manifest: null

  readonly property string homeDir: Quickshell.env("HOME") || ""
  readonly property string moduleName: manifest && manifest.id
    ? String(manifest.id) : "io.github.glasschan.appimage"

  // argv for the backend CLI: shared precedence policy in Model.js so the
  // panel, bar and service can never disagree.
  readonly property var backendCommand: Model.backendCommandFor(
    manifest, moduleName, homeDir, Model.state.backendCommand)

  // Update sweeps download release metadata; give them the same room the
  // panel's check gets.
  readonly property int fetchTimeoutMs: 120000
  // Startup repair is bounded like a fetch; failure is silent.
  readonly property int repairTimeoutMs: 60000
  // Floor for any scheduled delay: 0 minutes means "check soon", not "spawn
  // python during shell startup".
  readonly property int minScheduleMs: 60000

  // In-flight Backend.run contexts (null while idle), fed back by the Process
  // and Timer handlers below. One pair each so concurrent backend calls can
  // never stomp each other's context.
  property var fetchCtx: null
  property var settingsCtx: null
  property var listCtx: null
  property var repairCtx: null
  property var launchScanCtx: null

  // False until the first --settings answer lands; guards the revision
  // subscription so the startup write doesn't double-schedule.
  property bool settingsLoaded: false
  property int seenSettingsRevision: -1
  property var unsubscribe: null
  // Launched-AppImage detection: zero idle polling. One baseline scan after
  // settings load, then a debounced one-shot scan on Hyprland openwindow and
  // on a panel-open revision bump. seenLaunchKeys dedupes by
  // pid:started:path for the shell session.
  property var seenLaunchKeys: ({})
  property bool launchBaselineDone: false
  property bool launchScanQueued: false
  property int seenPanelOpenRevision: -1

  // Background job adoption. jobsDir mirrors the backend's
  // plugin_state_dir()/jobs layout. jobSurfaced maps desktop id to the
  // state@job-cycle already surfaced this shell session (see
  // surfaceJobDecision); notifyQueue carries the bounded notify-send backlog.
  property var notifyCtx: null
  property var notifyQueue: []
  property var jobSurfaced: ({})
  // Durable "Update all" pump (Model.state.updateAllQueue): true only while
  // this service is shifting an id out of the queue (guards re-entrant
  // changed() notifications during the shift).
  property var updateAllSpawnCtx: null
  property bool updateAllPumping: false
  readonly property string jobsDir:
    (Quickshell.env("XDG_STATE_HOME") || homeDir + "/.local/state")
    + "/" + moduleName + "/jobs"

  function syncFromModel() {
    pumpUpdateAllQueue()
    var panelRev = Model.state.panelOpenRevision
    if (panelRev !== root.seenPanelOpenRevision && root.settingsLoaded) {
      root.seenPanelOpenRevision = panelRev
      root.scheduleLaunchScan()
    }
    var revision = Model.state.settingsRevision
    if (revision === root.seenSettingsRevision) return
    root.seenSettingsRevision = revision
    if (root.settingsLoaded) root.reschedule(false)
  }

  // Called once on each loadSettings branch: a panel opened before settings
  // finished is folded into the baseline scan rather than lost, and the
  // baseline scan coalesces with any pending panel-open scan.
  function afterSettingsLoaded() {
    var panelRev = Model.state.panelOpenRevision
    if (panelRev > root.seenPanelOpenRevision) root.seenPanelOpenRevision = panelRev
    root.scheduleLaunchScan()
  }

  // Debounced one-shot launch scan trigger: bursts of Hyprland events or a
  // panel open collapse into a single --scan-launched call.
  function scheduleLaunchScan() {
    launchScanDebounce.restart()
  }

  function requestLaunchScan() {
    if (backendCommand.length === 0) return
    if (launchScanCtx) {
      launchScanQueued = true
      return
    }
    var ctx = Backend.run(launchScanProc, launchScanTimer, backendCommand,
      ["--scan-launched", "--json"], { timeoutMs: 10000 }, function(result) {
        launchScanCtx = null
        handleLaunchScanResult(result)
        if (root.launchScanQueued) {
          root.launchScanQueued = false
          root.requestLaunchScan()
        }
      })
    launchScanCtx = ctx && ctx.active ? ctx : null
  }

  function handleLaunchScanResult(result) {
    if (!result.ok) {
      console.warn("appimage service: scan-launched failed:",
        result.error, Backend.elide(result.stderr || result.stdout))
      return
    }
    var parsed = Model.parseLaunchScanJson(result.stdout)
    if (!parsed.ok) {
      console.warn("appimage service: scan-launched unparsable:", parsed.error)
      return
    }
    var launches = parsed.launches
    if (!root.launchBaselineDone) {
      // First success establishes the baseline: AppImages already running
      // when the shell starts are not news.
      for (var b = 0; b < launches.length; b++) {
        var baseKey = Model.launchSeenKey(launches[b])
        if (baseKey !== "") root.seenLaunchKeys[baseKey] = true
      }
      root.launchBaselineDone = true
      return
    }
    for (var i = 0; i < launches.length; i++) {
      var launch = launches[i]
      var key = Model.launchSeenKey(launch)
      if (key === "" || root.seenLaunchKeys[key] === true) continue
      root.seenLaunchKeys[key] = true
      var path = String(launch.path || "")
      if (Model.isLaunchDismissed(path)) continue
      if (Model.offerLaunch(path, String(launch.name || ""))) {
        notifyDesktop(Model.strings.notifyLaunchTitle,
          Model.formatTemplate(Model.strings.notifyLaunchBody,
            [String(launch.name || "")]))
      }
    }
  }

  // (Re)arm the single check timer: `first` waits the login delay, every
  // later arm waits one interval. Disabled settings stop the timer.
  function reschedule(first) {
    checkTimer.stop()
    if (!Model.state.settings.enabled) return
    var minutes = first
      ? Model.state.settings.delayMinutes
      : Model.state.settings.intervalMinutes
    checkTimer.interval = Math.max(root.minScheduleMs, Math.round(minutes * 60000))
    checkTimer.restart()
  }

  // The single tail for every completed fetch.
  function scheduleNext() {
    reschedule(false)
  }

  // Short-floor repath for a tick that could not run because the previous
  // sweep is still in flight: the check is delayed, not lost.
  function scheduleRetry() {
    checkTimer.stop()
    checkTimer.interval = root.minScheduleMs
    checkTimer.restart()
  }

  // One-shot settings read at startup. On failure the store's tolerant
  // defaults stand and we still schedule, so a dev checkout without an
  // installed backend stays quiet.
  function loadSettings() {
    var ctx = Backend.run(settingsProc, settingsTimer, backendCommand,
      ["--settings", "--json"], {}, function(result) {
        settingsCtx = null
        if (result.ok) {
          var parsed = Model.parseSettingsJson(result.stdout)
          if (parsed.ok) {
            // The revision bump routes through syncFromModel; settingsLoaded
            // stays false until now so the first check gets the login delay.
            Model.applySettings(parsed.settings)
            settingsLoaded = true
            reschedule(true)
            afterSettingsLoaded()
            checkJobs()
            return
          }
        }
        console.warn("appimage service: settings load failed, using defaults",
          result.error, Backend.elide(result.stderr || result.stdout))
        settingsLoaded = true
        reschedule(true)
        afterSettingsLoaded()
        checkJobs()
      })
    settingsCtx = ctx && ctx.active ? ctx : null
  }

  // One-shot startup repair: clobbered desktop entries and entries left
  // pointing at a moved plugin directory are re-pointed once per shell
  // start. Never called from the check/list loops; failures stay quiet.
  function repairEntries() {
    if (repairCtx || backendCommand.length === 0) return
    var ctx = Backend.run(repairProc, repairTimer, backendCommand,
      ["--repair-entries", "--json"], { timeoutMs: repairTimeoutMs },
      function(result) {
        repairCtx = null
        if (!result.ok) return
      })
    repairCtx = ctx && ctx.active ? ctx : null
  }

  // --fetch-updates exits 0 even offline (offline:true, empty updates); an
  // offline answer must NOT clear the badge, so only a real online result
  // reaches applyUpdates. Never notifies: the backend sent the desktop
  // notification itself before this returns.
  //
  // INVARIANT: every fetch completion rearms exactly once. fetch() ends in
  // exactly one scheduleRetry() (tick could not run), or it spawns one run
  // whose onDone ends in exactly one scheduleNext(). Nothing else arms
  // checkTimer, so a path that skipped the rearm would silently kill the
  // service.
  function fetch() {
    if (fetchCtx || !Model.claimUpdateCheck("service")) {
      // Our own sweep is still running or a panel-initiated sweep owns the
      // flight.
      scheduleRetry()
      return
    }
    var ctx = Backend.run(fetchProc, fetchTimer, backendCommand,
      ["--fetch-updates", "--json"], { timeoutMs: fetchTimeoutMs }, function(result) {
        fetchCtx = null
        Model.releaseUpdateCheck("service")
        if (result.ok) {
          var parsed = Model.parseUpdatesJson(result.stdout)
          // An offline empty list says nothing about newly integrated apps,
          // so the self-heal runs on real online results only.
          if (parsed.ok && !parsed.offline) {
            Model.applyUpdates(parsed.updates)
            selfHealBadge(parsed.updates)
          }
        } else {
          console.warn("appimage service: fetch-updates failed:",
            result.error, Backend.elide(result.stderr || result.stdout))
        }
        scheduleNext()
        // Adoption runs strictly after the rearm, so it can never delay the
        // sweep cadence.
        checkJobs()
      })
    // A synchronous onDone (no-backend-command) has already rearmed; ctx.active
    // is false then, fetchCtx stays null.
    fetchCtx = ctx && ctx.active ? ctx : null
  }

  // One --list-installed refresh per service snapshot. `after(parsed)` runs
  // after setItems with the parse result (null on transport failure). Returns
  // false when a listing is already in flight; the next sweep retries.
  function refreshListing(after) {
    if (listCtx) return false
    var ctx = Backend.run(listProc, listTimer, backendCommand,
      ["--list-installed", "--json"], {}, function(result) {
        listCtx = null
        var parsed = null
        if (result.ok) {
          parsed = Model.parseListJson(result.stdout)
          if (parsed.ok) {
            // The runtime verdict (fuse2 probe) rides every listing.
            Model.setItems(parsed.items, parsed.runtime)
          } else {
            console.warn("appimage service: list unparsable:", parsed.error)
          }
        } else {
          console.warn("appimage service: list failed:",
            result.error, Backend.elide(result.stderr || result.stdout))
        }
        if (typeof after === "function") after(parsed)
      })
    listCtx = ctx && ctx.active ? ctx : null
    return true
  }

  // Badge self-heal: applyUpdates only merges into ids the store already
  // holds from the startup sync, so an app integrated after the shell started
  // stayed badge-blind until someone opened the panel. One --list-installed
  // refresh fixes that. The heal owns no timer; the fetch already rearmed.
  function selfHealBadge(updates) {
    var unknown = false
    for (var i = 0; i < updates.length; i++) {
      if (!Model.findItem(updates[i].id)) { unknown = true; break }
    }
    if (!unknown) return
    refreshListing(function(parsed) {
      if (parsed && parsed.ok) Model.applyUpdates(updates)
    })
  }

  // ---- background job adoption ---------------------------------------------
  //
  // Reads the background update-job documents (backend/CONTRACT.md, writer
  // backend/omarchy_appimage/jobs.py, parser lib/JobDocs.js) and surfaces
  // their finished outcomes once per job cycle per shell session. Called only
  // from the startup settings read and the end of a completed sweep, never
  // from its own timer.
  //
  // No directory listing: Quickshell 0.3's Io module has no Dir type. The
  // candidate set is Model.state.items, so paths derive from backend-provided
  // ids, never raw directory entries.
  function checkJobs() {
    // With auto-checks disabled the service stays completely idle.
    if (!Model.state.settings.enabled) return
    var items = Model.state.items
    if (!items || items.length === 0) return
    for (var i = 0; i < items.length; i++) {
      try {
        adoptJobDocument(String((items[i] && items[i].id) || ""))
      } catch (e) {
        // The helpers below never throw; this is insurance only.
        console.warn("appimage service: job adoption skipped:", e)
      }
    }
  }

  // One candidate app: validate the id, read its document, adopt it.
  function adoptJobDocument(desktopId) {
    // Job documents exist only for real desktop ids (the file stem is the id
    // minus ".desktop"); a null id falls back to the AppImage path and can
    // never have a document.
    if (!/\.desktop$/.test(desktopId)) return
    // Shared stem rule (lib/JobDocs.js jobDocumentStem, mirror of jobs.py
    // _job_stem): the path is always one flat component inside the jobs dir,
    // never a traversal.
    var stem = JobDocs.jobDocumentStem(desktopId)
    if (stem === "") return
    jobView.path = ""       // force a re-read even when the previous
    jobView.path = jobsDir + "/" + stem + ".json"  // candidate had this path
    // Inline completion, same contract as PanelJobs.pumpJobReads: without
    // waitForJob() a missing document's async load never completes on this
    // Quickshell, and blockLoading hands back the PREVIOUS file's content.
    jobView.waitForJob()
    var text = String(jobView.text() || "")
    // `null`, not `true`: QML cannot probe a pid, so pass the "caller cannot
    // probe" verdict and let the heartbeat rule decide; `true` would make
    // pidDead unreachable.
    var adopted = JobDocs.adoptDocument(text, null, Date.now())
    // Missing, aged out or corrupt: skip silently like the rest of the
    // service's failures.
    if (adopted.parseError !== "") return
    // Act only on a document that belongs to the app we meant to read; the
    // parse layer is tolerant, the id check is ours.
    if (String(adopted.decision.desktopId) !== desktopId) return
    surfaceJobDecision(adopted.decision, desktopId)
  }

  // Notify once per job cycle per shell session: jobSurfaced[desktopId] holds
  // the outcome state plus the job cycle (state@started) already surfaced. A
  // different cycle is news again, and an active document clears the record
  // so a retry's outcome surfaces again.
  function surfaceJobDecision(decision, desktopId) {
    var state = decision.state
    if (state === "active") {
      delete jobSurfaced[desktopId]   // a new cycle began; its outcome is news again
      return
    }
    if (state !== "done" && state !== "error" && state !== "interrupted") return
    if (jobSurfaced[desktopId] === state + "@" + decision.started) return
    jobSurfaced[desktopId] = state + "@" + decision.started
    var name = jobAppName(desktopId)
    if (state === "done") {
      // Terminal truths retire the mirrored pending verdict at once (the
      // backend records the same outcome); a listing refresh then reconciles
      // the installed version/rows and the bar badge without waiting for a
      // panel open or the next sweep. A failed/skipped-running job keeps the
      // verdict because nothing was proven about the release.
      if (decision.status === "updated" || decision.status === "up-to-date") {
        var retired = Model.retirePendingUpdate(desktopId)
        if (retired || decision.status === "updated") refreshListing()
      }
      // Only a genuinely installed release is news: up-to-date and
      // skipped-running were answers to an update the user started in the
      // panel, where the status row already showed them.
      if (decision.status !== "updated") return
      var updatedBody
      if (decision.newVersion !== "") {
        updatedBody = Model.formatTemplate(Model.strings.notifyUpdatedBody,
          [name, decision.newVersion])
      } else if (decision.message !== "") {
        updatedBody = Model.formatTemplate(Model.strings.notifyUpdatedMessageBody,
          [name, decision.message])
      } else {
        updatedBody = Model.formatCount(name, Model.strings.notifyUpdatedFallbackBody)
      }
      notifyDesktop(Model.strings.notifyUpdatedTitle, Backend.elide(updatedBody, 160))
    } else if (state === "error") {
      var why = decision.errorText !== "" ? decision.errorText : decision.message
      var failedBody = why !== ""
        ? Model.formatTemplate(Model.strings.notifyFailedBody,
            [name, Backend.elide(why, 160)])
        : Model.formatCount(name, Model.strings.notifyFailedFallbackBody)
      notifyDesktop(Model.strings.notifyFailedTitle, failedBody)
    } else {
      notifyDesktop(Model.strings.notifyInterruptedTitle,
        Model.formatCount(name, Model.strings.notifyInterruptedBody))
    }
  }

  function jobAppName(desktopId) {
    var item = Model.findItem(desktopId)
    if (item && String(item.name) !== "") return String(item.name)
    return desktopId.substring(0, desktopId.length - 8)
  }

  // Notify-send through the shared Backend.run seam: title and body travel as
  // single argv arguments, never through a shell. A missing binary or non-zero
  // exit is a console.warn. Notifications queue behind the single in-flight
  // send; the queue is bounded and beyond it drops, since the panel still
  // shows the state.
  function notifyDesktop(title, body) {
    if (notifyCtx) {
      if (notifyQueue.length >= 8) return
      notifyQueue.push([title, body])
      return
    }
    var ctx = Backend.run(notifyProc, notifyTimer,
      ["notify-send", "-a", Model.strings.notifyAppName, "--expire-time=5000"],
      [title, body], {}, function(result) {
        notifyCtx = null
        if (!result.ok) {
          console.warn("appimage service: notify-send failed:",
            result.error, Backend.elide(result.stderr || result.stdout))
        }
        drainNotifyQueue()
      })
    notifyCtx = ctx && ctx.active ? ctx : null
  }

  function drainNotifyQueue() {
    if (notifyCtx || notifyQueue.length === 0) return
    var next = notifyQueue.shift()
    notifyDesktop(next[0], next[1])
  }

  // ---- durable "Update all" queue -------------------------------------------
  //
  // PanelUpdates' consent card appends pending ids to Model.state.updateAllQueue
  // and this service (which outlives the panel) drains it one spawn at a time.
  // The consent card is the --kill-running grant, so every spawn carries it.
  // A failed/refused spawn is reported against the app and the pump continues
  // with the next queued id; nothing stalls behind a refused spawn.
  function pumpUpdateAllQueue() {
    if (updateAllPumping || updateAllSpawnCtx) return
    if (Model.updateAllQueueLength() === 0) return
    updateAllPumping = true
    var id = ""
    var item = null
    var found = false
    while (Model.updateAllQueueLength() > 0) {
      id = Model.updateAllQueueShift()
      if (id === "") break
      item = Model.findItem(id)
      // An app that left the store or already has an active job is skipped;
      // only a genuinely spawnable item leaves the loop with found=true.
      if (!item || Model.jobActive(id)) continue
      found = true
      break
    }
    if (!found) {
      updateAllPumping = false
      return
    }
    if (backendCommand.length === 0) {
      Model.updateAllQueueClear()
      Model.setError(Model.strings.backendMissing)
      updateAllPumping = false
      return
    }
    var spawnId = id
    var spawnName = String(item.name || item.id)
    var spawnStatus = Model.formatCount(spawnName, Model.strings.updating)
    // Status/error/job mutations announce through changed() and re-enter this
    // pump via syncFromModel; the guard (and the still-set spawn context in the
    // callback) keeps a notification from shifting the queue behind the spawn
    // that is being launched or answered.
    Model.setStatus(spawnStatus)
    var ctx = Backend.run(updateAllSpawnProc, updateAllSpawnTimer, backendCommand,
      ["--update", spawnId, "--yes", "--json", "--async", "--kill-running"], {},
      function(result) {
        if (Model.state.status === spawnStatus) Model.clearStatus()
        var action = Model.parseActionJson(result.stdout)
        if (result.ok && action.ok && action.result === "job-started") {
          Model.adoptJobDecision(spawnId,
            JobDocs.provisionalActiveDecision(spawnId))
        } else {
          var detail = action.error !== ""
            ? action.error
            : (action.message !== ""
                ? action.message
                : (result.timedOut ? Model.strings.timeout
                    : (result.error || Model.strings.backendFailed)))
          Model.setError(Model.appErrorBanner(spawnName, detail), spawnId)
        }
        updateAllSpawnCtx = null
        pumpUpdateAllQueue()
      })
    if (ctx && ctx.active) updateAllSpawnCtx = ctx
    updateAllPumping = false
    // A synchronous onDone (no-backend-command) left no context behind, so
    // nothing else would pump the rest of the queue.
    if (!updateAllSpawnCtx && Model.updateAllQueueLength() > 0) pumpUpdateAllQueue()
  }

  Component.onCompleted: {
    syncFromModel()
    unsubscribe = Model.subscribe(syncFromModel)
    loadSettings()
    repairEntries()
  }

  Component.onDestruction: {
    if (unsubscribe) unsubscribe()
    checkTimer.stop()
    notifyTimer.stop()
    launchScanTimer.stop()
    launchScanDebounce.stop()
  }

  Process {
    id: fetchProc
    command: []
    stdout: StdioCollector {
      id: fetchStdout
      waitForEnd: true
      // streamed producer-side bound (see Backend.feedStream)
      onRead: function(data) { Backend.feedStream(root.fetchCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: fetchStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.fetchCtx, "stderr", data) }
    }
    onStarted: Backend.markStarted(root.fetchCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.fetchCtx, exitCode, fetchStdout.text, fetchStderr.text)
    }
  }

  Timer {
    id: fetchTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.fetchCtx)
  }

  Process {
    id: settingsProc
    command: []
    stdout: StdioCollector {
      id: settingsStdout
      waitForEnd: true
      // streamed producer-side bound (see Backend.feedStream)
      onRead: function(data) { Backend.feedStream(root.settingsCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: settingsStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.settingsCtx, "stderr", data) }
    }
    onStarted: Backend.markStarted(root.settingsCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.settingsCtx, exitCode, settingsStdout.text, settingsStderr.text)
    }
  }

  Timer {
    id: settingsTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.settingsCtx)
  }

  // Short-call pair for the badge self-heal's --list-installed.
  Process {
    id: listProc
    command: []
    stdout: StdioCollector {
      id: listStdout
      waitForEnd: true
      // streamed producer-side bound (see Backend.feedStream)
      onRead: function(data) { Backend.feedStream(root.listCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: listStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.listCtx, "stderr", data) }
    }
    onStarted: Backend.markStarted(root.listCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.listCtx, exitCode, listStdout.text, listStderr.text)
    }
  }

  Timer {
    id: listTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.listCtx)
  }

  // Dedicated one-shot spawn pair for the startup --repair-entries pass;
  // never shares a context with settings, listing or fetch traffic.
  Process {
    id: repairProc
    command: []
    stdout: StdioCollector {
      id: repairStdout
      waitForEnd: true
      // streamed producer-side bound (see Backend.feedStream)
      onRead: function(data) { Backend.feedStream(root.repairCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: repairStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.repairCtx, "stderr", data) }
    }
    onStarted: Backend.markStarted(root.repairCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.repairCtx, exitCode, repairStdout.text, repairStderr.text)
    }
  }

  Timer {
    id: repairTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.repairCtx)
  }

  // Single-slot reader for job documents. Adoption reads them synchronously
  // (preload + waitForJob) and stays plain JS. blockLoading is deliberately
  // NOT used: on this Quickshell it defers loads past text() and hands back
  // the previous file's content.
  FileView {
    id: jobView
    path: ""
    preload: true
    printErrors: false
  }

  // Dedicated spawn pair for the durable Update-all pump; like PanelUpdates'
  // spawn pair it never shares the short-call pair with refresh traffic.
  Process {
    id: updateAllSpawnProc
    command: []
    stdout: StdioCollector {
      id: updateAllSpawnStdout
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.updateAllSpawnCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: updateAllSpawnStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.updateAllSpawnCtx, "stderr", data) }
    }
    onStarted: Backend.markStarted(root.updateAllSpawnCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.updateAllSpawnCtx, exitCode,
        updateAllSpawnStdout.text, updateAllSpawnStderr.text)
    }
  }

  Timer {
    id: updateAllSpawnTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.updateAllSpawnCtx)
  }

  // Fire-and-forget pair for job-outcome notifications, same wiring as
  // listProc; a runaway notify-send is killed by the watchdog like any call.
  Process {
    id: notifyProc
    command: []
    stdout: StdioCollector {
      id: notifyStdout
      waitForEnd: true
      // streamed producer-side bound (see Backend.feedStream)
      onRead: function(data) { Backend.feedStream(root.notifyCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: notifyStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.notifyCtx, "stderr", data) }
    }
    onStarted: Backend.markStarted(root.notifyCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.notifyCtx, exitCode, notifyStdout.text, notifyStderr.text)
    }
  }

  Timer {
    id: notifyTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.notifyCtx)
  }

  Timer {
    id: checkTimer
    repeat: false
    onTriggered: root.fetch()
  }

  // Dedicated one-shot spawn pair for `--scan-launched --json`; never shares
  // a context with settings, listing, fetch or repair traffic.
  Process {
    id: launchScanProc
    command: []
    stdout: StdioCollector {
      id: launchScanStdout
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.launchScanCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: launchScanStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(root.launchScanCtx, "stderr", data) }
    }
    onStarted: Backend.markStarted(root.launchScanCtx)
    onExited: function(exitCode) {
      Backend.handleExit(root.launchScanCtx, exitCode, launchScanStdout.text, launchScanStderr.text)
    }
  }

  Timer {
    id: launchScanTimer
    repeat: false
    onTriggered: Backend.handleTimeout(root.launchScanCtx)
  }

  // Hyprland creates a window when a user launches an AppImage: debounce and
  // scan once. Service failures stay silent (warn in the scan handler only).
  Connections {
    target: Hyprland
    function onRawEvent(event) {
      if (event && event.name === "openwindow") root.scheduleLaunchScan()
    }
  }

  Timer {
    id: launchScanDebounce
    interval: 250
    repeat: false
    onTriggered: root.requestLaunchScan()
  }
}
