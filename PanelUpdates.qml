import QtQuick
import Quickshell.Io
import "lib/Backend.js" as Backend
import "lib/JobDocs.js" as JobDocs

// Update controller for Panel.qml: the row Update flow, the force-quit consent
// card and the "Update all" consent hand-off. Non-visual wiring; the consent
// card state stays on the panel and the durable "Update all" queue lives in the
// engine-wide Model store, drained by Service.qml's single pump. The single-row
// spawn runs on the DEDICATED Process/Timer pair owned here, because the shared
// short-call pair would let an in-flight re-list or update check synthetically
// fail the click.
Item {
  id: updatesCtl

  // The owning panel (untyped on purpose: no import cycle).
  property var panel

  // Context for the in-flight single-row --update --async spawn (null while
  // idle), fed back by the dedicated Process/Timer pair below.
  property var spawnCtx: null

  // One-click update. The click only spawns: `--update --async` answers
  // job-started (exit 0) or an error document (exit 1) within milliseconds, and
  // the transfer runs outside this panel's process tree, reaching the row
  // through its job document. A running app is the one exception: the confirm
  // card is shown instead. The `running` flag comes from the last listing and
  // can be stale: stale-but-running only grants a close the backend finds
  // nothing to do with; stale-but-not-running is caught by the backend.
  function requestUpdate(item) {
    if (!item || item.id === "") return
    if (panel.modelApi.jobActive(item.id)) return
    if (item.running === true) {
      // Only one consent card at a time: the row's force-quit card replaces
      // the batch card and the other way round.
      dismissUpdateAll()
      panel.forceQuitId = item.id
      panel.forceQuitName = item.name !== "" ? item.name : item.id
      panel.forceQuitPids = item.runningPids > 0 ? item.runningPids : 0
      return
    }
    updateItem(item, false)
  }

  function dismissForceQuit() {
    panel.forceQuitId = ""
    panel.forceQuitName = ""
    panel.forceQuitPids = 0
  }

  // Confirm: run exactly the async job, now with the --kill-running grant (the
  // backend closes the app at job start and again before the atomic replace).
  function confirmForceQuit() {
    var id = panel.forceQuitId
    var name = panel.forceQuitName
    if (id === "") return
    // Same enablement predicate as the card's confirm button: never dismiss
    // the card and then silently do nothing when a job is already active.
    if (panel.modelApi.jobActive(id)) {
      panel.modelApi.setTransientStatus(panel.strings.operationBusy)
      return
    }
    dismissForceQuit()
    updateItem({ id: id, name: name }, true)
  }

  // ---- "Update all" ---------------------------------------------------------
  //
  // One action for every pending app. The click OPENS the consent card and
  // starts nothing; only the explicit accept spawns the jobs. An app with
  // no pending release, or whose verdict is false, is never named and never
  // closed.
  function requestUpdateAll() {
    var ids = panel.modelApi.pendingUpdateIds()
    if (ids.length === 0) return
    // Only one consent card at a time (see requestUpdate).
    dismissForceQuit()
    var apps = []
    for (var i = 0; i < ids.length; i++) {
      var item = panel.modelApi.findItem(ids[i])
      if (!item) continue
      apps.push({ id: item.id, name: item.name,
                  running: item.running === true,
                  runningPids: item.runningPids > 0 ? item.runningPids : 0 })
    }
    if (apps.length === 0) return
    panel.updateAllApps = apps
    panel.updateAllOpen = true
  }

  // Dismiss: nothing is spawned, nothing is closed.
  function dismissUpdateAll() {
    panel.updateAllOpen = false
    panel.updateAllApps = []
    panel.modelApi.updateAllQueueClear()
  }

  // Accept: one background job per app through --update --async. The consent
  // card is the --kill-running grant. Each app gets its OWN job, so the
  // backend's per-app claim still refuses a second update of the same app.
  function confirmUpdateAll() {
    if (!panel.updateAllOpen) return
    // Same predicate as the card's confirmEnabled binding: no pending apps
    // means the confirm is disabled; refuse without dismissing the card.
    if (panel.modelApi.pendingUpdateIds().length === 0) {
      panel.modelApi.setTransientStatus(panel.strings.operationBusy)
      return
    }
    var apps = panel.updateAllApps
    panel.updateAllOpen = false
    panel.updateAllApps = []
    var ids = []
    for (var i = 0; i < apps.length; i++) ids.push(apps[i].id)
    // Durable: the queue lives in the engine-wide store and Service.qml (which
    // outlives this panel) drains it one spawn at a time, so closing the panel
    // right after confirming cannot lose the remaining apps.
    panel.modelApi.updateAllQueueAppend(ids)
  }

  function updateItem(item, killRunning) {
    if (!item || item.id === "") return
    // Per-app single flight: a row with an active job refuses here (the
    // button is disabled too; the backend refuses a second job regardless).
    if (panel.modelApi.jobActive(item.id)) return
    if (panel.backendCommand.length === 0) {
      panel.modelApi.setError(panel.strings.backendMissing)
      return
    }
    // Single flight on the spawn pair itself: a second --update --async while
    // one spawn is still answering would overwrite spawnCtx and misroute
    // the first reply.
    if (spawnCtx && spawnCtx.active === true) return
    panel.modelApi.clearError()
    panel.modelApi.setStatus(panel.modelApi.formatCount(item.name, panel.strings.updating))
    var args = ["--update", item.id, "--yes", "--json", "--async"]
    if (killRunning === true) args.push("--kill-running")
    // Default watchdog on purpose: this call is over in milliseconds.
    var ctx = Backend.run(updateSpawnProc, updateSpawnTimer, panel.backendCommand,
        args, {},
        function(result) {
      updatesCtl.spawnCtx = null
      if (result.ok) {
        var doc = Backend.parseJson(result.stdout)
        if (doc && doc.result === "job-started") {
          // The row may spin before the job's first document write lands: adopt
          // a provisional active decision and read the real document right
          // away. Every later state replaces this, so the spinner can never
          // outlive its document.
          panel.jobStartGraces[item.id] = Date.now()
          panel.modelApi.adoptJobDecision(item.id,
            JobDocs.provisionalActiveDecision(item.id))
        } else {
          // job-started is the only success shape --async reports.
          panel.modelApi.setError(panel.modelApi.appErrorBanner(item.name,
            panel.strings.backendFailed + " (update)"), item.id)
        }
      } else {
        // Refusals arrive as error documents; the backend's own message
        // surfaces verbatim.
        panel.reportFailure(result, "update", item)
      }
      // Converge the row with whatever its job document says now; in the
      // refusal case the already-running job's document is what the row should
      // show.
      panel.queueJobRead(item.id)
      panel.pumpJobReads()
    })
    // A synchronous onDone (no-backend-command) has already finished; ctx.active
    // is false then, the ctx stays null.
    spawnCtx = ctx && ctx.active ? ctx : null
  }

  // Dedicated spawn pair for --update --async: the click must never queue
  // behind the shared backendProc's single flight, which would synthetically
  // fail the spawn. The default 15 s watchdog bounds only the spawn, never the
  // detached transfer.
  Process {
    id: updateSpawnProc
    command: []
    stdout: StdioCollector {
      id: updateSpawnStdout
      waitForEnd: true
      // streamed producer-side bound (see Backend.feedStream)
      onRead: function(data) { Backend.feedStream(updatesCtl.spawnCtx, "stdout", data) }
    }
    stderr: StdioCollector {
      id: updateSpawnStderr
      waitForEnd: true
      onRead: function(data) { Backend.feedStream(updatesCtl.spawnCtx, "stderr", data) }
    }
    // Proof of spawn: separates "python3 missing" (never started) from
    // "ran and failed" in the failure reporting.
    onStarted: Backend.markStarted(updatesCtl.spawnCtx)
    onExited: function(exitCode) {
      Backend.handleExit(updatesCtl.spawnCtx, exitCode, updateSpawnStdout.text, updateSpawnStderr.text)
    }
  }

  Timer {
    id: updateSpawnTimer
    repeat: false
    onTriggered: Backend.handleTimeout(updatesCtl.spawnCtx)
  }
}
