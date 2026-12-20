// ---- launched unintegrated AppImage prompt contract ------------------------
// parseLaunchScanJson / launchSeenKey and the session-scoped launch offer
// store consumed by Service.qml, Panel.qml and BarWidget.qml.

import { Model, check } from "../core.mjs"

export function run() {
  const S = Model.strings

  // Copy pinned by the shared Model contract.
  check("L1 launch prompt strings are exact",
    S.launchPromptTitle === "Integrate this AppImage?"
    && S.launchPromptHint === "It was launched but is not in your AppImages yet."
    && S.launchPromptIntegrate === "Integrate"
    && S.launchPromptDismiss === "Not now"
    && S.launchPromptKeysHint === "Esc skips this time"
    && S.notifyLaunchTitle === "AppImage launched"
    && S.notifyLaunchBody === "%1 is not integrated — open AppImage for Omarchy to add it"
    && S.barTooltipLaunch === "AppImage to integrate")

  // Valid scan document with coercion and empty-path filtering.
  const valid = Model.parseLaunchScanJson(JSON.stringify({
    schema_version: 1,
    launches: [
      { path: "/apps/Foo.AppImage", name: "Foo", pid: "1234", started: 1700000000 },
      { path: "/apps/Bar.AppImage", name: "Bar", pid: -5, started: "0" },
      { path: "", name: "Ghost", pid: 1, started: 2 },
      { path: "/apps/Baz.AppImage", name: null, pid: "bad", started: null }
    ]
  }))
  check("L2 valid scan parses ok", valid.ok === true && valid.error === "")
  check("L3 valid scan keeps non-empty entries only",
    valid.launches.length === 3, String(valid.launches.length))
  check("L4 valid scan normalizes exact fields",
    valid.launches[0].path === "/apps/Foo.AppImage"
    && valid.launches[0].name === "Foo"
    && valid.launches[0].pid === 1234
    && valid.launches[0].started === 1700000000)
  check("L5 negative and invalid ints coerce to 0",
    valid.launches[1].pid === 0 && valid.launches[1].started === 0
    && valid.launches[2].name === "" && valid.launches[2].pid === 0
    && valid.launches[2].started === 0)

  const empty = Model.parseLaunchScanJson('{"schema_version":1,"launches":[]}')
  check("L6 empty launches list is ok",
    empty.ok === true && Array.isArray(empty.launches) && empty.launches.length === 0)

  check("L7 invalid JSON is not ok",
    Model.parseLaunchScanJson("not json").ok === false)
  check("L8 non-object document is not ok",
    Model.parseLaunchScanJson("[1,2]").ok === false)
  check("L9 missing launches is not ok",
    Model.parseLaunchScanJson('{"schema_version":1}').ok === false)
  check("L10 non-array launches is not ok",
    Model.parseLaunchScanJson('{"schema_version":1,"launches":{}}').ok === false)

  check("L11 launchSeenKey exact literal",
    Model.launchSeenKey({ path: "/x/App.AppImage", name: "App", pid: 42, started: 99 })
      === "42:99:/x/App.AppImage")
  check("L12 launchSeenKey tolerant int coercion",
    Model.launchSeenKey({ path: "/x/App.AppImage", pid: "42", started: "99" })
      === "42:99:/x/App.AppImage")
  check("L13 launchSeenKey empty for missing path",
    Model.launchSeenKey({ path: "", pid: 1, started: 2 }) === ""
    && Model.launchSeenKey(null) === "")

  // Clear any prior state from earlier cases is unnecessary (new store), but
  // start from a known-empty offer list defensively.
  for (const offer of Model.launchOffers()) Model.removeLaunchOffer(offer.path)

  let notified = 0
  const unsubscribe = Model.subscribe(() => { notified++ })

  check("L14 offerLaunch adds once",
    Model.offerLaunch("/x/One.AppImage", "One") === true
    && Model.launchOfferCount() === 1
    && Model.hasLaunchOffer("/x/One.AppImage") === true)
  check("L15 offerLaunch dedupes by path",
    Model.offerLaunch("/x/One.AppImage", "Other") === false
    && Model.launchOfferCount() === 1)
  check("L16 offerLaunch refuses empty path",
    Model.offerLaunch("", "Empty") === false
    && Model.launchOfferCount() === 1)
  check("L17 offerLaunch notifies subscribers",
    notified === 1, String(notified))

  const copy = Model.launchOffers()
  copy.push({ path: "/x/Copy.AppImage", name: "Copy" })
  check("L18 launchOffers returns a shallow copy",
    Model.launchOfferCount() === 1
    && Model.launchOffers().length === 1)

  // Esc skip: removes without a session dismissal marker.
  const beforeRemove = notified
  check("L19 removeLaunchOffer removes once",
    Model.removeLaunchOffer("/x/One.AppImage") === true
    && Model.launchOfferCount() === 0
    && Model.hasLaunchOffer("/x/One.AppImage") === false
    && Model.isLaunchDismissed("/x/One.AppImage") === false)
  check("L20 removeLaunchOffer notifies and second call is false",
    notified === beforeRemove + 1
    && Model.removeLaunchOffer("/x/One.AppImage") === false)
  check("L21 offerLaunch still allowed after Esc skip",
    Model.offerLaunch("/x/One.AppImage", "One") === true)

  // "Not now": removes AND remembers dismissal for the session.
  const beforeDismiss = notified
  check("L22 dismissLaunchOffer removes and marks dismissed",
    Model.dismissLaunchOffer("/x/One.AppImage") === true
    && Model.launchOfferCount() === 0
    && Model.isLaunchDismissed("/x/One.AppImage") === true)
  check("L23 dismissLaunchOffer notifies",
    notified === beforeDismiss + 1)
  check("L24 offerLaunch refuses a dismissed path",
    Model.offerLaunch("/x/One.AppImage", "One") === false
    && Model.launchOfferCount() === 0)

  // Panel-open revision notification.
  const baseRevision = Model.state.panelOpenRevision
  const beforeOpen = notified
  Model.notePanelOpened()
  check("L25 notePanelOpened increments revision",
    Model.state.panelOpenRevision === baseRevision + 1,
    String(Model.state.panelOpenRevision))
  check("L26 notePanelOpened notifies subscribers",
    notified === beforeOpen + 1)

  unsubscribe()
}
