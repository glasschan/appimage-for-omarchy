import QtQuick

// Settings controller for Panel.qml: the update-check cadence working copies,
// the --settings re-read and the per-key --set-setting save chain. Non-visual
// wiring; every backend call rides the panel's shared callBackend pair.
Item {
  id: settingsCtl

  // The owning panel (untyped on purpose: no import cycle).
  property var panel

  // Working copies the card mutates. Save pushes them key by key through
  // --set-setting and the store is re-read.
  property bool settingsBusy: false
  property bool editEnabled: true
  property int editInterval: 360
  property int editDelay: 5
  property var pendingSettingKeys: []

  // Model.state is a plain JS object, so a binding that reads it never
  // invalidates when the store changes. Without this stamp settingsDirty kept
  // whatever it last computed: after a successful save the card still said
  // "Unsaved changes" and the gear refused to close it.
  property int storeStamp: 0

  // The shared backend Process is single-flight: a call started while another
  // one runs comes back as a WAIT, not a failure. A WAIT used to abort the
  // save chain and the reload threw the user's edit away, so a background
  // poll was enough to lose it. Save now re-queues the key and retries on a
  // short timer, bounded so a wedged backend still ends in a visible failure.
  property int settingSaveRetries: 0
  readonly property int maxSettingSaveRetries: 80
  readonly property int settingSaveRetryMs: 250

  readonly property bool settingsDirty: {
    // Touch the stamp so this binding depends on it (see storeStamp).
    var stamp = storeStamp
    var settings = panel.modelApi.state.settings
    return editEnabled !== settings.enabled
      || editInterval !== settings.intervalMinutes
      || editDelay !== settings.delayMinutes
  }

  // Pour the store's settings into the card's working copies.
  function mirrorEditFields() {
    var settings = panel.modelApi.state.settings
    editEnabled = settings.enabled
    editInterval = settings.intervalMinutes
    editDelay = settings.delayMinutes
    // The working copies may be unchanged (a reload right after a save), so
    // bump the stamp to make settingsDirty re-evaluate against the store.
    storeStamp++
  }

  function discardSettings() {
    mirrorEditFields()
    panel.settingsOpen = false
  }

  // Re-read --settings from the backend so the card shows truth (opening
  // the card, and the tail of saveSettings, both land here).
  function loadSettingsCard() {
    if (panel.backendCommand.length === 0 || settingsBusy) return
    settingsBusy = true
    panel.callBackend(["--settings", "--json"], null, function(result) {
      settingsBusy = false
      if (result.ok) {
        var parsed = panel.modelApi.parseSettingsJson(result.stdout)
        if (parsed.ok) {
          panel.modelApi.applySettings(parsed.settings)
        } else {
          panel.modelApi.setError(panel.friendlyParseError(parsed.error))
        }
      } else {
        panel.reportFailure(result, "settings")
      }
      mirrorEditFields()
      // settingsBusy just cleared without necessarily changing the store.
      panel.tryConsumePendingDrop()
    })
  }

  // Save the cadence: one --set-setting per changed key, then re-read the
  // document so the card (and the service, via the settingsRevision bump)
  // converges on what the backend actually stored.
  function saveSettings() {
    if (settingsBusy) return
    var storeSettings = panel.modelApi.state.settings
    var queue = []
    var interval = Math.max(15, Math.min(10080, editInterval))
    var delay = Math.max(0, Math.min(1440, editDelay))
    if (editEnabled !== storeSettings.enabled)
      queue.push("update_check_enabled=" + (editEnabled ? "true" : "false"))
    if (interval !== storeSettings.intervalMinutes)
      queue.push("update_check_interval_minutes=" + interval)
    if (delay !== storeSettings.delayMinutes)
      queue.push("update_check_delay_minutes=" + delay)
    if (queue.length === 0) {
      panel.modelApi.setStatus(panel.strings.settingsSaved)
      return
    }
    settingsBusy = true
    settingSaveRetries = 0
    pendingSettingKeys = queue
    runNextSettingSave()
  }

  function runNextSettingSave() {
    if (!settingsBusy) return
    if (pendingSettingKeys.length === 0) {
      settingRetryTimer.stop()
      pendingSettingKeys = []
      settingSaveRetries = 0
      settingsBusy = false
      loadSettingsCard()
      panel.modelApi.setStatus(panel.strings.settingsSaved)
      return
    }
    var kv = pendingSettingKeys.shift()
    panel.callBackend(["--set-setting", kv, "--json"], null, function(result) {
      if (result.wait === true
          && settingSaveRetries < maxSettingSaveRetries) {
        // Another operation owns the shared Process: keep the key and try
        // again shortly instead of dropping the edit (see settingSaveRetries).
        pendingSettingKeys.unshift(kv)
        settingSaveRetries++
        settingRetryTimer.restart()
        return
      }
      if (result.wait === true) {
        // Still busy after the whole retry budget (a --list-updates sweep
        // holds the shared Process for up to its 120 s watchdog): keep the
        // edit and say so, so Save can be pressed again. Reloading here would
        // silently revert what the user typed.
        settingRetryTimer.stop()
        pendingSettingKeys = []
        settingSaveRetries = 0
        settingsBusy = false
        panel.reportFailure(result, "set-setting")
        return
      }
      if (!result.ok) {
        // Abort the chain on failure; the reload keeps the card honest
        // about what actually stuck.
        settingRetryTimer.stop()
        pendingSettingKeys = []
        settingSaveRetries = 0
        settingsBusy = false
        panel.reportFailure(result, "set-setting")
        loadSettingsCard()
        return
      }
      runNextSettingSave()
    })
  }

  Timer {
    id: settingRetryTimer
    interval: settingsCtl.settingSaveRetryMs
    repeat: false
    onTriggered: settingsCtl.runNextSettingSave()
  }
}
