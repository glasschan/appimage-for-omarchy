import QtQuick
import qs.Commons
import "lib/Backend.js" as Backend

// Per-app update-source editor controller for Panel.qml (the inline editor
// under each row). Non-visual wiring: the editor's state stays on the panel;
// this controller owns the open/close/rebuild/save flow and the asynchronous
// --get-update-source prefill. All calls ride the panel's shared callBackend
// pair.
Item {
  id: sourceEditor

  // The owning panel (untyped on purpose: no import cycle).
  property var panel

  // Prefill request generation: closing/switching rows makes any late answer
  // stale so it cannot overwrite the newly opened editor.
  property int prefillGeneration: 0
  property int prefillAttempts: 0
  property string prefillItemId: ""
  // User edits made while a prefill was in flight: the callback must never
  // clobber edited values or a manager the user already picked.
  property bool userEditedManager: false
  property var userEditedKeys: ({})

  // Retry --get-update-source when the shared backend process is busy: a wait
  // is not a failure and must not leave a blank form looking loaded.
  Timer {
    id: prefillRetryTimer
    interval: 300
    repeat: false
    onTriggered: sourceEditor.requestPrefill()
  }

  function hasFieldEdits() {
    for (var key in userEditedKeys) {
      if (userEditedKeys[key] === true) return true
    }
    return false
  }

  function staticWarningFor(managerName, url, optedIn) {
    if (managerName !== "StaticFileUpdater") return ""
    if (optedIn === true) return ""
    var text = String(url || "").trim()
    if (text === "") return ""
    var path = text.split("#")[0].split("?")[0]
    if (/\.zsync$/i.test(path)) return ""
    return panel.modelApi.staticUrlWarning()
  }

  // A non-empty static warning is cautionary: it stays until corrected or
  // dismissed. Every path that re-derives sourceWarning publishes through
  // here so prefill cannot downgrade it to a 5 s transient notice.
  function publishStickyWarning() {
    if (panel.sourceWarning === "") return false
    panel.sourceError = ""
    panel.modelApi.setStatus(panel.sourceWarning, true)
    return true
  }

  function refreshStaticWarning(url) {
    var oldWarning = panel.sourceWarning
    var warning = staticWarningFor(panel.sourceEditManager, url,
      panel.sourceEditValues["allow_unverified"] === "true")
    panel.sourceWarning = warning
    if (publishStickyWarning()) return
    if (oldWarning !== "" && panel.modelApi.state.statusSticky === true) {
      panel.modelApi.clearStatus()
    } else {
      panel.modelApi.noteOutcome(panel.sourceEditId)
    }
  }

  // Seed the manager dropdown (empty = no source configured) and blank field
  // values, then pre-fill the stored source asynchronously via
  // --get-update-source (--list-installed carries the manager name only, never
  // its config). Clicking the same row's gear again toggles the editor closed.
  function openSourceEditor(item) {
    if (!item) return
    if (panel.sourceEditId === item.id) {
      closeSourceEditor()
      return
    }
    // Name/manager first: the per-row editor's Dropdown `value` binding derives
    // from panel.sourceEditManager and its visible binding from sourceEditId,
    // so both must be live before sourceEditId lands last.
    panel.sourceEditName = item.name
    panel.sourceEditManager = item.manager
    userEditedManager = false
    userEditedKeys = {}
    panel.sourceWarning = ""
    panel.sourceError = ""
    panel.sourceUnsetConfirmId = ""
    rebuildSourceEditValues()
    panel.sourceEditId = item.id
    // Switched rows empty the previous row's Repeater model, which destroys its
    // fields.
    panel.textFieldFocusCount = 0
    panel.sourceDropdownOpen = false
    scrollToSourceEditor(item)
    startPrefill(item)
  }

  // Scroll the edited row (not the bottom of the list) into view so its
  // expanded inline editor is visible. Uses the row's real y when the
  // Repeater delegate can be located, otherwise an estimated row height, and
  // clamps to the short-list case where content fits without scrolling.
  function scrollToSourceEditor(item) {
    Qt.callLater(function() {
      if (panel.sourceEditId !== item.id) return
      var flick = panel.listFlickRef
      if (!flick) return
      var index = panel.items.indexOf(item)
      if (index < 0) {
        index = 0
        for (var j = 0; j < panel.items.length; j++) {
          if (panel.items[j] && panel.items[j].id === item.id) {
            index = j
            break
          }
        }
      }
      var row = null
      if (panel.listColRef) {
        var kids = panel.listColRef.children
        for (var i = 0; i < kids.length; i++) {
          var child = kids[i]
          if (!child || !child.modelData) continue
          if (child.modelData === item
              || (item && child.modelData.id === item.id)) {
            row = child
            break
          }
        }
      }
      var estimated = Style.font.body + Style.font.caption * 3
        + Style.spacing.xxs * 3 + Style.spacing.sm * 2 + Style.spacing.xs
      var y = row ? row.y : index * estimated
      var maxY = Math.max(0, flick.contentHeight - flick.height)
      flick.contentY = Math.max(0, Math.min(maxY, y - Style.spacing.xs))
    })
  }

  function startPrefill(item) {
    prefillGeneration++
    prefillAttempts = 0
    prefillItemId = item.id
    prefillRetryTimer.stop()
    panel.sourceLoading = true
    panel.sourcePrefillFailed = false
    // Loading disables Save (and the fields) until the stored source is
    // known: saving the blank defaults would overwrite allow_prereleases etc.
    panel.sourceBusy = true
    panel.modelApi.setStatus(panel.strings.loading)
    requestPrefill()
  }

  function requestPrefill() {
    var itemId = prefillItemId
    if (itemId === "" || panel.sourceEditId !== itemId) return
    var item = panel.modelApi.findItem(itemId)
    if (!item) {
      panel.sourceLoading = false
      panel.sourceBusy = false
      panel.sourcePrefillFailed = true
      if (panel.modelApi.snapshot().status === panel.strings.loading) {
        panel.modelApi.clearStatus()
      }
      panel.tryConsumePendingDrop()
      return
    }
    var generation = prefillGeneration
    if (panel.backendCommand.length === 0) {
      if (generation !== prefillGeneration) return
      failPrefill(item, panel.strings.backendMissing)
      return
    }
    panel.callBackend(["--get-update-source", itemId, "--json"], null,
        function(result) {
      if (generation !== prefillGeneration || panel.sourceEditId !== itemId) return
      if (result.wait === true) {
        // Shared Process busy: retry shortly while keeping the form marked
        // loading, rather than returning silently with defaults on screen.
        if (prefillAttempts < 10) {
          prefillAttempts++
          prefillRetryTimer.restart()
          return
        }
        // The shared process stayed busy through every retry: report the
        // wait (not a parse failure) and fail closed so no defaults save.
        panel.modelApi.setStatus(panel.strings.operationBusy)
        failPrefill(item)
        return
      }
      finishPrefill(item, result)
    })
  }

  // Finish a prefill while the loading/busy flags are still set: a store
  // change during error/status reporting must not let a parked bar-widget drop
  // open the picker and close the editor mid-update. Flags clear at the end.
  function endPrefill(hadLoadingStatus) {
    panel.sourceLoading = false
    panel.sourceBusy = false
    if (hadLoadingStatus
        && panel.modelApi.snapshot().status === panel.strings.loading) {
      panel.modelApi.clearStatus()
    }
    if (panel.sourceWarning !== "" && panel.sourceEditId !== "") {
      publishStickyWarning()
    }
    panel.tryConsumePendingDrop()
  }

  function failPrefill(item, message) {
    panel.sourcePrefillFailed = true
    if (message) {
      panel.modelApi.setError(panel.modelApi.appErrorBanner(item.name, message),
        item.id)
    }
    endPrefill(true)
  }

  function finishPrefill(item, result) {
    var hadLoadingStatus = panel.modelApi.snapshot().status === panel.strings.loading
    var failed = false
    if (!result.ok) {
      panel.reportFailure(result, "get-update-source", item)
      failed = true
    } else {
      var doc = Backend.parseJson(result.stdout)
      if (!doc || typeof doc !== "object" || doc.result === "error") {
        var detail = doc && doc.result === "error" && doc.error
          ? String(doc.error) : panel.friendlyParseError("")
        panel.modelApi.setError(panel.modelApi.appErrorBanner(item.name, detail),
          item.id)
        failed = true
      } else if (doc.result === "no-source") {
        // Nothing stored to preserve: the row's defaults are the real state.
        failed = false
      } else if (doc.result !== "ok") {
        panel.modelApi.setError(
          panel.modelApi.appErrorBanner(item.name, panel.strings.backendFailed),
          item.id)
        failed = true
      } else {
        applyPrefillDoc(item, doc)
      }
    }
    panel.sourcePrefillFailed = failed
    endPrefill(hadLoadingStatus)
  }

  function applyPrefillDoc(item, doc) {
    // User already picked a manager: keep their manager and field state.
    if (userEditedManager) return
    var config = doc.config && typeof doc.config === "object" ? doc.config : {}
    var docManager = typeof doc.manager === "string" ? doc.manager : ""
    var edited = hasFieldEdits()
    if (docManager !== "" && docManager !== panel.sourceEditManager) {
      // Swapping the field set under user edits would discard them.
      if (edited) return
      panel.sourceEditManager = docManager
      rebuildSourceEditValues()
    }
    for (var key in config) {
      // Never clobber a field the user already edited.
      if (userEditedKeys[key] === true) continue
      panel.sourceEditValues[key] = String(config[key])
    }
    if (panel.sourceEditManager === "StaticFileUpdater") {
      panel.sourceWarning = staticWarningFor(panel.sourceEditManager,
        panel.sourceEditValues["url"] || "",
        panel.sourceEditValues["allow_unverified"] === "true")
      publishStickyWarning()
    } else {
      panel.sourceWarning = ""
      if (panel.modelApi.state.statusSticky === true) {
        panel.modelApi.clearStatus()
      }
    }
    // Key writes carry no change signal, so republish the filled map as one
    // replacement to make every binding re-read.
    var filled = {}
    for (var k in panel.sourceEditValues) filled[k] = panel.sourceEditValues[k]
    panel.sourceEditValues = filled
  }

  function closeSourceEditor() {
    var wasPrefillLoading = panel.sourceLoading
    prefillGeneration++
    prefillRetryTimer.stop()
    prefillItemId = ""
    panel.sourceEditId = ""
    panel.sourceEditName = ""
    panel.sourceEditManager = ""
    panel.sourceEditValues = {}
    panel.sourceLoading = false
    panel.sourcePrefillFailed = false
    panel.sourceWarning = ""
    panel.sourceError = ""
    panel.sourceUnsetConfirmId = ""
    if (panel.modelApi.snapshot().status === panel.strings.loading) {
      panel.modelApi.clearStatus()
    }
    // Only a prefill-owned busy flag ends with the editor; an in-flight save
    // keeps its own busy claim until its callback returns.
    if (wasPrefillLoading) panel.sourceBusy = false
    // Loader-destroyed fields may never deliver their final
    // activeFocusChanged(false); zero the count so the key catcher cannot stay
    // blocked forever.
    panel.textFieldFocusCount = 0
    panel.sourceDropdownOpen = false
  }

  function rebuildSourceEditValues() {
    var mgr = panel.modelApi.managersByName()[panel.sourceEditManager]
    var values = {}
    if (mgr) {
      for (var i = 0; i < mgr.fields.length; i++) {
        values[mgr.fields[i].key] = mgr.fields[i].type === "bool" ? "false" : ""
      }
    }
    // Reset before the model swap re-creates the Loader-held fields, for the
    // same skipped-leave reason as closeSourceEditor.
    panel.textFieldFocusCount = 0
    panel.sourceEditValues = values
    panel.sourceWarning = staticWarningFor(panel.sourceEditManager, "", false)
  }

  // User picked a manager from the dropdown: this is an explicit source
  // edit, so a failed/stale prefill can no longer overwrite it.
  function selectManager(value) {
    userEditedManager = true
    userEditedKeys = {}
    panel.sourceEditManager = value
    panel.sourcePrefillFailed = false
    panel.sourceError = ""
    panel.modelApi.noteOutcome(panel.sourceEditId)
    rebuildSourceEditValues()
    if (value === "StaticFileUpdater") {
      // No URL yet; the warning appears once a non-.zsync URL is entered.
      panel.sourceWarning = staticWarningFor(value, "", false)
    }
  }

  function setSourceValue(key, value) {
    // Storage only: mutate without reassigning so a field's text binding
    // never re-evaluates mid-typing. rebuildSourceEditValues and the async
    // pre-fill in openSourceEditor are the only writers that replace the
    // object (both outside a typing session).
    panel.sourceEditValues[key] = value
    userEditedKeys[key] = true
    panel.sourceError = ""
    if (panel.sourceEditManager === "StaticFileUpdater"
        && (key === "url" || key === "allow_unverified")) {
      refreshStaticWarning(panel.sourceEditValues["url"] || "")
    }
  }

  // Plain-language failure copy for the inline source error; raw stderr only
  // ever reaches console.warn so diagnostics never leak into the UI.
  function sourceFailureMessage(result) {
    if (result.wait === true) return panel.strings.operationBusy
    if (result.timedOut) return panel.strings.timeout
    if (result.spawnFailed || result.error === "no-backend-command") {
      return panel.strings.backendMissing
    }
    var doc = Backend.parseJson(result.stdout)
    if (doc && doc.result === "error" && doc.error) return String(doc.error)
    return panel.modelApi.backendFailureCopy()
  }

  function reportSourceFailure(result, what) {
    var raw = result && (result.stderr || result.stdout)
    if (raw && String(raw) !== "") {
      console.warn("[appimage] " + what + " failed: " + String(raw))
    }
    panel.sourceError = sourceFailureMessage(result)
  }

  // Persist the edited source. argv keeps every token a single literal: ids,
  // keys and values never meet a shell. Empty string fields are skipped; the
  // backend validates what its manager needs and answers with a clean
  // {"result":"error"} document otherwise.
  function saveSource() {
    if (panel.sourceBusy || panel.sourceLoading || panel.sourceEditId === ""
        || panel.sourceEditManager === "") return
    // Failed prefill must not silently save the blank defaults, especially a
    // bool that would overwrite the stored allow_prereleases=true.
    if (panel.sourcePrefillFailed) return
    var editId = panel.sourceEditId
    var manager = panel.sourceEditManager
    var warning = ""
    if (manager === "StaticFileUpdater") {
      var url = String(panel.sourceEditValues["url"] || "").trim()
      warning = staticWarningFor(manager, url,
        panel.sourceEditValues["allow_unverified"] === "true")
      if (warning !== "") {
        // A plain static URL without the opt-in is check-only; save anyway
        // and keep the cautionary status visible.
        panel.sourceWarning = warning
        publishStickyWarning()
      }
    }
    var args = ["--set-update-source", editId, "--manager",
                manager, "--json"]
    var mgr = panel.modelApi.managersByName()[manager]
    if (mgr) {
      for (var i = 0; i < mgr.fields.length; i++) {
        var field = mgr.fields[i]
        var value = panel.sourceEditValues[field.key]
        if (value === undefined) continue
        var text = field.type === "bool"
          ? (value === "true" ? "true" : "false")
          : String(value).trim()
        if (text === "") continue
        args.push(field.key + "=" + text)
      }
    }
    panel.sourceBusy = true
    panel.modelApi.clearError()
    panel.callBackend(args, null, function(result) {
      panel.sourceBusy = false
      if (result.ok) {
        panel.sourceError = ""
        panel.modelApi.setStatus(panel.strings.sourceSaved)
        if (warning !== "") {
          // the saved transient must not bury the check-only caution
          panel.modelApi.setStatus(warning, true)
        }
        panel.modelApi.clearError()
        if (panel.sourceEditId === editId) closeSourceEditor()
      } else {
        reportSourceFailure(result, "set-update-source")
      }
      // Manager names ride on --list-installed; refresh the rows.
      panel.refresh()
    })
  }

  function unsetSource() {
    if (panel.sourceBusy || panel.sourceEditId === "") return
    var editId = panel.sourceEditId
    panel.sourceBusy = true
    panel.modelApi.clearError()
    panel.callBackend(["--set-update-source", editId, "--unset", "--json"], null,
        function(result) {
      panel.sourceBusy = false
      if (result.ok) {
        panel.sourceError = ""
        panel.modelApi.setStatus(panel.strings.sourceUnsetDone)
        panel.modelApi.clearError()
        if (panel.sourceEditId === editId) closeSourceEditor()
      } else {
        reportSourceFailure(result, "set-update-source")
      }
      panel.refresh()
    })
  }
}
