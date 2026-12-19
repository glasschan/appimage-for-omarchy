// ---- UI critique polish contract -------------------------------------------
// Copy, row-source derivation, quick-pick dedupe, update-all disclosure,
// status stickiness and plain-language backend error copy. Each helper is a
// public Model seam consumed by the QML views so the behavior is specified
// here before the views change.

import { Model, check } from "../core.mjs"

export function run() {
  const S = Model.strings

  // F7/F29: Unset is renamed and confirmed two-click.
  check("F7/F29 remove-source copy",
    S.sourceUnset === "Remove source"
    && S.sourceUnsetConfirm === "Remove source?")

  // F29: placeholder names every supported forge.
  check("F29 picker placeholder names all forges",
    ["GitHub", "GitLab", "Codeberg", "Forgejo"].every((n) =>
      S.pickerPlaceholder.includes(n)),
    S.pickerPlaceholder)

  // F28: missing-python copy points to the card that auto-appears.
  check("F28 backendMissing points to card above",
    S.backendMissing.includes("card above")
    && !/Reopen/i.test(S.backendMissing),
    S.backendMissing)

  // F16: static URL warning is actionable plain language.
  check("F16 static URL warning is actionable",
    typeof S.staticUrlWarning === "string"
    && S.staticUrlWarning.includes(".zsync")
    && S.staticUrlWarning.includes("GitHub")
    && S.staticUrlWarning.includes("Allow unverified updates")
    && !S.staticUrlWarning.includes("StaticFileUpdater"),
    S.staticUrlWarning)
  check("F16 staticUrlWarning helper returns the copy",
    Model.staticUrlWarning() === S.staticUrlWarning)

  // F20: python card copy is concise and names the command separately.
  check("F20 python copy is concise",
    S.pythonMissingHint.includes("Python 3")
    && !S.pythonMissingHint.includes("backend is a Python script")
    && S.pythonMissingHint.length < 180,
    S.pythonMissingHint)
  check("F20 python command string is exact",
    S.pythonInstallCommandText === "/usr/bin/omarchy pkg add python")

  // F24: shortcuts are discoverable.
  check("F24 shortcuts hint names all three keys",
    S.shortcutsHint.includes("r") && S.shortcutsHint.includes("Refresh")
    && S.shortcutsHint.includes("i") && S.shortcutsHint.includes("Integrate")
    && S.shortcutsHint.includes("u") && S.shortcutsHint.includes("Check updates"),
    S.shortcutsHint)

  // F17: unset rows say so instead of silently dropping a line.
  check("F17 no-source copy",
    S.noUpdateSource === "No update source"
    && Model.sourceLine({ manager: "" }) === S.noUpdateSource,
    Model.sourceLine({ manager: "" }))
  check("F17 sourceLine maps known manager",
    Model.sourceLine({ manager: "GithubUpdater" }) === S.managerGithub)
  check("F17 sourceLine marks embedded source",
    Model.sourceLine({ manager: "GithubUpdater", embeddedSource: true })
      === Model.formatCount(S.managerGithub, S.sourceEmbedded))
  check("F17 sourceLine falls back to raw manager name",
    Model.sourceLine({ manager: "FutureUpdater" }) === "FutureUpdater")

  // F8/F22: settings ranges and unsaved copy exist.
  check("F8 ranges hint names both ranges",
    S.settingsRangesHint.includes("15") && S.settingsRangesHint.includes("10080")
    && S.settingsRangesHint.includes("1440"),
    S.settingsRangesHint)
  check("F22 unsaved settings copy",
    S.settingsUnsaved.includes("Unsaved changes"))

  // F15: raw backend output never reaches the banner copy.
  check("F15 backend failure copy is plain and actionable",
    typeof S.backendRetryHint === "string" && S.backendRetryHint.length > 0
    && Model.backendFailureCopy()
      === S.backendFailed + " — " + S.backendRetryHint
    && Model.backendFailureCopy("Traceback: SECRET_TOKEN")
      === Model.backendFailureCopy(),
    Model.backendFailureCopy("Traceback: SECRET_TOKEN"))

  // F25: quick-pick paths de-duplicate while preserving order.
  const picks = Model.dedupeQuickPicks([
    { name: "a.AppImage", path: "/home/u/Downloads/a.AppImage" },
    { name: "b.AppImage", path: "/home/u/downloads/b.AppImage" },
    { name: "a-link.AppImage", path: "/home/u/Downloads/a.AppImage" },
    { name: "empty.AppImage", path: "" },
    { name: "b-link.AppImage", path: "/home/u/downloads/b.AppImage" }
  ])
  check("F25 dedupeQuickPicks keeps first occurrence per path",
    picks.length === 2
    && picks[0].name === "a.AppImage" && picks[0].path === "/home/u/Downloads/a.AppImage"
    && picks[1].name === "b.AppImage" && picks[1].path === "/home/u/downloads/b.AppImage",
    JSON.stringify(picks))

  // F31: update-all summary exposes count and hidden overflow.
  const five = ["A", "B", "C", "D", "E"].map((n, i) => ({
    id: n.toLowerCase() + ".desktop", name: n, running: false
  }))
  const summary5 = Model.updateAllSummary(five)
  check("F31 update-all summary exposes appCount and moreCount",
    summary5.appCount === 5 && summary5.moreCount === 2,
    JSON.stringify(summary5))
  check("F31 update-all summary still names all apps",
    summary5.appsLine.includes("A") && summary5.appsLine.includes("E"))
  const summary2 = Model.updateAllSummary(five.slice(0, 2))
  check("F31 no overflow for short batch",
    summary2.appCount === 2 && summary2.moreCount === 0)
  check("F31 update-all disclosure copy",
    S.showAllApps.includes("%1") && S.showFewerApps.length > 0
    && S.moreApps.includes("%1"))

  // F30: cautionary status stays until dismissed; confirmations still expire.
  Model.setStatus("Saved")
  check("F30 plain status is not sticky", Model.state.statusSticky === false)
  Model.setStatus("Plain static URLs can't be verified", true)
  check("F30 sticky status survives",
    Model.state.statusSticky === true
    && Model.snapshot().statusSticky === true
    && Model.state.status.includes("static"))
  Model.clearStatus()
  check("F30 clearStatus clears stickiness",
    Model.state.status === "" && Model.state.statusSticky === false
    && Model.snapshot().statusSticky === false)
  Model.setTransientStatus("One operation at a time")
  check("F30 transient status is not sticky",
    Model.state.statusSticky === false)
  Model.clearStatus()

  // F26: removal confirms what happened to the files.
  check("F26 removed copy names Trash",
    S.removedToTrash.includes("Trash"), S.removedToTrash)

  // F26: undo copy and action-response parsing.
  check("F26 undo copy is exact",
    S.undo === "Undo" && S.removedUndoDone === "Removed app restored",
    JSON.stringify({ undo: S.undo, removedUndoDone: S.removedUndoDone }))
  check("F26 undo copy is non-empty",
    typeof S.undo === "string" && S.undo.length > 0
    && typeof S.removedUndoDone === "string" && S.removedUndoDone.length > 0)
  const removedRestorable = Model.parseActionJson(
    '{"schema_version":1,"result":"removed","restorable":true,"app":null}')
  check("F26 parseActionJson exposes restorable true",
    removedRestorable.ok === true
    && removedRestorable.result === "removed"
    && removedRestorable.restorable === true,
    JSON.stringify(removedRestorable))
  const removedPlain = Model.parseActionJson(
    '{"schema_version":1,"result":"removed","app":null}')
  check("F26 parseActionJson defaults restorable false",
    removedPlain.ok === true
    && removedPlain.result === "removed"
    && removedPlain.restorable === false,
    JSON.stringify(removedPlain))
  const restored = Model.parseActionJson(
    '{"schema_version":1,"result":"restored","restored_paths":["/x/a.appimage"]}')
  check("F26 parseActionJson accepts restored result",
    restored.ok === true && restored.result === "restored",
    JSON.stringify(restored))
}
