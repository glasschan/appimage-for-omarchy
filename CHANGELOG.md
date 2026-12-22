# Changelog

Release notes for AppImage for Omarchy, newest first. The current version
lives in `manifest.json`; GitHub Releases also publishes auto-generated notes
for each tag.

### 0.18.0

- **Alpha-tinted icons paint again.** Qt's SVG rasterizer drops strokes
  written as an 8-digit ARGB hex or an rgba() string, so any Tabler icon
  tinted with alpha vanished. A disabled action button dims its icon to
  alpha 0.4 — during an update the row's update and remove buttons
  disappeared instead of dimming, and the dimmed empty-state glyphs
  vanished too. Icons now tint with an opaque RGB hex and carry alpha on
  the Image.

### 0.17.0

- **Prompt to integrate AppImages launched outside the plugin.** Launching
  an AppImage that is not in the app list raises a desktop notification and
  an accent dot on the bar, and the panel shows an Integrate / Not now card
  when opened. Integrate runs the usual preview first; Not now remembers
  that file (a replaced file asks again). Detection is event-driven from
  Hyprland's `openwindow` event (plus a scan on panel open), so there is no
  polling and no daemon. Backend: new `--scan-launched` and
  `--dismiss-launch` commands.
- **Update progress on its own row line.** A running update now renders its
  percentage and downloaded/total bytes on a separate line below the
  pending-release status instead of sharing that line.

### 0.16.0

- **Settings card Save and Cancel work again.** Cancel and Escape no
  longer fail on the update-check cadence card, and Save keeps an edit
  made while the shared backend was busy instead of reverting it (the
  unsaved-changes marker also clears after a successful save).
- **Per-app opt-in for unverified static URL updates.** A plain
  `StaticFileUpdater` source is check-only by default; setting the
  optional `allow_unverified` key on that app lets `--update`, `--async`
  and Update all install under the reduced assurance (HTTPS, AppImage
  magic bytes, advertised size) and reports `verification: "size"`,
  `installable: true` with an "unverified" tag. Digest-backed sources are
  unchanged.
- **"Update available" for versionless pending releases.** A plain static
  source names no version, so the row now says "update available" next to
  the "unverified" tag instead of only the tag.
- **Readable modal consent cards.** The Update-all and force-quit cards
  now sit on an opaque popup surface with an urgent tint, so the app list
  no longer bleeds through their text.

### 0.15.1

- **Allow large SquashFS AppImages via in-memory metadata.** Legitimate
  AppImages with more than 20 000 inodes (such as mkw-recomp and bbport)
  previously failed `--integrate`/`--update`. The pure-Python VFS reader
  now has its own 100 000-inode / 1 GiB metadata quota while external
  disk extractors and their listing/sanitization backstops keep the
  stricter 20 000-entry / 512 MiB quota; the stricter quota is enforced
  before any external extractor runs (#67). Thanks to @murilocb for
  reporting #67 with real-world measurements.

### 0.15.0

- **Update DwarFS AppImages in place.** Some modern AppImages carry a
  DwarFS payload instead of SquashFS, so metadata extraction cannot read
  them and updates previously aborted after a verified download. Updates
  now detect DwarFS v1/v2 from the ELF payload header and replace the
  payload atomically under the install lock using the existing desktop
  entry, syncing `X-AppImage-Version` and the apps.ini version with full
  rollback on failure. Magicless DwarFS type-2 images are detected too,
  unsupported DwarFS major versions and `--keep-both` are refused before
  writing, and integrating a brand-new DwarFS image remains unsupported
  because its metadata cannot be extracted. Thanks to @murilocb for
  reporting #65 and contributing the original DwarFS update implementation
  in #66.

### 0.14.0

- **Undo the last removal.** Removing an app moves its files to the system
  Trash and records a removal journal; a new `--undo-remove` verb restores
  the last removal (files, `apps.ini` record, and update settings). Restore
  pre-flights every path, refuses to overwrite existing destination files,
  and rolls back partial moves. The panel's notice banner offers **Undo**
  after a removal and stays visible across status refreshes.
- **UI critique pass.** Header actions are right-aligned with tooltips and a
  divider; rows get clear hover/focus states and a persistent two-click
  remove arm with Cancel/Esc; settings and source editors guard unsaved
  changes and Escape dismisses them before the panel; static URL warnings
  stay sticky; backend errors use plain language; quick-pick options are
  de-duplicated; SafeTextField gains a bounded context menu with paste
  feedback; smaller copy and spacing fixes across cards and pickers.

### 0.13.2

- **Release publishing works without a checkout.** The publish job only
  downloads the built artifact and has no git checkout, so
  `gh release create` failed with `fatal: not a git repository` after all
  tests and packaging passed. The publish step now passes
  `--repo "$GITHUB_REPOSITORY"` explicitly.

### 0.13.1

- **Reliable QML compile gate on GitHub-hosted runners.** The pinned Arch
  container's `sway` package carries `cap_sys_nice=ep`; GitHub runners run
  containers without `CAP_SYS_NICE` in the bounding set, so `execve` failed
  with `Operation not permitted` and the release never reached packaging.
  The container now strips that file capability before launching headless
  sway. Also ignores the local `.codegraph/` tool cache.

### 0.13.0

- **Update-check cadence settings stick.** The interval and delay fields in
  Settings never wrote back to the panel's working copy, so Save saw no
  change and sent nothing; the spin fields were also effectively unusable.
  They are now directly editable text fields with practical step buttons,
  signal edits through the same path as the other settings, and save as
  entered.
- **Errors stay until dismissed.** A successful background listing refresh
  cleared the error banner, so a failed remove, integrate, or source save
  vanished within seconds. Listing refreshes no longer clear an unrelated
  error, and the status timer re-arms when an error clears.
- **Preview and picker focus behave predictably.** Closing the picker
  invalidates in-flight preview responses, so a late result can no longer
  reopen the preview for an unseen app. Opening the picker focuses the path
  field, and Escape walks back through preview, picker, then panel without
  installing anything unconfirmed.
- **Lists update in place.** Model mutations no longer rebuild every row
  delegate, and the job poll reads only active or just-started jobs, adopts
  all of them before signalling once, and coalesces redundant panel syncs.
  Focus and inline editors survive background refreshes.
- **Removal reports what happened and honours ownership.** Only entries
  proven to belong to the plugin — a live `apps.ini` record or the plugin's
  own entry-point `Exec` shape — are listed or removable; a third-party
  desktop entry that merely points at an AppImage is left alone. Removing an
  app whose AppImage could not be deleted reports a partial result with the
  surviving paths instead of claiming success.
- **Exec environments survive integration.** Environment assignments in an
  AppImage's desktop entry (`env VAR=...`) are preserved on the installed
  entry, and desktop actions keep their own environments. Quoting round-trips
  safely, and arguments containing `=` are no longer mistaken for assignments.
- **Install paths and names are safe.** Home and XDG paths containing spaces
  no longer produce desktop entries in a different directory; only the file
  stem is sanitised. Desktop ids are checked against other XDG applications
  directories and plugin records so a new app cannot overwrite or shadow an
  existing launcher.
- **Keep-both updates keep their source.** When a KEEP update installs a new
  copy alongside the old one, the update source is copied to the new record
  and only the replaced entry's verdict is retired, so the new copy keeps
  updating.
- **Multi-architecture releases pick the right asset.** Release asset
  selection now treats aarch64/arm64 hosts symmetrically with x86_64, so a
  release shipping both architectures updates instead of reporting none.
- **GitHub and forge URLs are matched accurately.** Hosts are normalised
  (case, trailing dot, ports) so authentic GitHub URLs cannot fall into
  reduced-assurance handling, and percent-encoded owners, tags, and asset
  names are decoded for matching while the download URL stays exact. Known
  providers fail closed rather than silently downgrading verification.
- **Plain static URLs are clear about being check-only.** Saving a static
  source without a `.zsync` control file warns that it cannot be verified or
  installed, and the badge/update actions ignore entries marked not
  installable.
- **Background updates and Update all stay in sync.** A background job that
  proves an app updated retires its pending update even while the panel is
  closed, so no phantom badge remains. The Update all queue now lives in the
  engine-wide store and survives a panel close, and consent cards handle long
  lists and keyboard confirmation safely.
- **Listing reads are read-only and polls are cheaper.** `--list-installed`
  no longer performs repairs; an explicit `--repair-entries` write path does.
  `apps.ini`, update state, and installs are guarded by cross-process locks
  and per-invocation caching, ELF and process probes avoid duplicate reads
  and spawns, and installed-file checks use a cheap identity pre-filter.
- **Installs are transactional and serialized.** A failed icon, desktop
  entry, or record write rolls back the new AppImage and icon instead of
  leaving an orphan. Concurrent integrations are serialized by an install
  lock, and the install plan's source identity is checked at copy time
  rather than trusting a second path resolution.
- **Icon gate, process attribution, and tokenised names line up.** The
  listing returns the exact icon paths it verified and QML loads only those.
  FUSE child processes are attributed by mount and process ancestry, with
  ambiguity refusing signals instead of matching by basename. A short or
  truncated ELF header reports an unknown architecture, and squashed symlink
  resolution has hop and cycle guards.
- **Security hardening.** State and job directories default to `0700`,
  config/state/job files to `0600`; temporary downloads, trash metadata, and
  job logs use exclusive/no-follow creation and fd-based truncation; desktop
  values reject all C0 controls; extractor metadata reads have aggregate
  byte and candidate caps and external extraction checks quotas before
  unpacking; untrusted names render as plain text.
- **Update checks no longer probe hardcoded third-party hosts.** A check
  contacts only the configured update sources and classifies network
  failures per source, so a self-hosted GitLab or Forgejo works even when
  GitHub or Fedora is unreachable.
- **CI, release, tests, and docs hardened.** CI compiles every QML entry
  point with real Quickshell in a pinned Arch container under headless sway
  (a skipped compile fails the job), extends the property gate to local
  component `id.member` references, tests Python 3.11 through 3.14 with the
  zstd CLI fallback, and shares `manifest-check.py` across CI and release.
  Tests are hermetic (generated squashfs fixtures, sandboxed XDG state),
  release packaging is reproducible with a SHA256, tag parity is verified
  for both tag pushes and dry runs, and release permissions are read-only
  except for publishing. The plugin version now comes solely from
  `manifest.json`, with updated contract, README, provenance notices, and
  dev-only lint/editor config.

### 0.12.1

- **Closed-panel notices are dismissed with the panel.** In-panel status
  lines and error banners live in the engine-wide store, which outlives the
  panel QML object. A notice still showing when the panel closed was
  re-mirrored on every reopen — and a status line could never clear itself,
  because its 5 s auto-hide timer died with the panel. Closing the panel now
  dismisses both. An integrate that dies with the panel keeps its own
  interruption explanation.
- **A removed app can be added back.** `already_integrated` compared the
  picked file's bytes against every AppImage in the managed folder, so a
  leftover with no desktop entry behind it — an app whose `.desktop` file
  was removed, a stale `apps.ini` record, or the managed copy the user
  re-picked — matched itself and blocked the integrate with
  "Already integrated". Only an AppImage a desktop entry backs counts now;
  everything else installs normally.
- **One app is one row.** The installed listing parsed every file in the
  applications directory, so a backup of a `.desktop` entry (`.bak-…`,
  `.desktop.disabled`, an editor swap file) showed up as a second app
  pointing at the same AppImage. Only file names ending in `.desktop` are
  entries now, per the FreeDesktop spec.
- **A normal quit no longer reads as a failed launch.** The launch verdict
  was armed on every click, but an unpinned click immediately closes the
  panel and destroys the 1.5 s settle timer, so nothing could judge the
  launch. The verdict then waited for the *next* open, and a present,
  non-running row raised "did not start." after the app had already been
  launched, used and quit. The verdict is now armed only while the panel
  stays open (pinned) and dropped when it closes.

### 0.12.0

- **Update feedback reaches the panel again.** This shell loads a QML
  *type* (a sibling `.qml` file instantiated by name) with its own copy of
  an imported `.pragma library` script: the panel's own `Model.js` and the
  one `PanelJobs.qml`/`PanelUpdates.qml`/`PanelIntegrate.qml`/
  `PanelSourceEditor.qml`/`PanelPython.qml` saw were different objects, and
  identical in URL and name. Every adopted job decision therefore landed
  in a store the panel never rendered, so a click on Update (or Update
  all) silently ran the job in the background with no progress, no
  "updated" banner, no failure banner, and no consent card for the batch.
  The panel now binds its own namespace to a `modelApi` property and every
  controller reaches the store through it — one instance, one truth.
- **`apps.ini` no longer records `name = update`.** The update path builds
  its element from the downloaded file (`<tmp>/update.appimage`), and that
  basename used to become the recorded app name. The record now takes the
  name from the desktop entry the install just wrote, minus the
  ` (<version>)` suffix the KEEP update logic appends.

### 0.11.5

- **Update feedback works again.** On Quickshell 0.3.2 an async
  `FileView` read of a missing file never completes — `onLoaded` and
  `onLoadFailed` never fire — so the panel's job-document reader hung on
  every absent document, the 5 s watchdog retired reads one by one, and
  no decision (live progress, done, error) ever reached a row. A real
  update ran to completion while the panel showed nothing at all. Both
  readers (the panel's and the service's) now complete every read inline
  with `waitForJob()`; the service's old `blockLoading` + `text()` idiom
  — which handed back the previous file's content — is gone with it.
  Rows now show the live download progress, the settled "updated"
  banner, and failure banners as designed. The Quickshell semantics the
  readers rely on are pinned by harness disk checks and a new FileView
  canary in `scripts/ci/qml-compile-check.sh`.

### 0.11.4

- **The icon display gate is per candidate.** The listing now reports
  `icon_safe` as `{"png": bool, "svg": bool}` — one verdict per existing
  icon file — and a row loads a candidate only when that candidate's own
  verdict is true. A `.png` that passes the sanitiser but fails to decode
  can no longer fall through to an unverified `.svg`. The sanitiser also
  refuses IHDR fields no conforming PNG decoder accepts (compression and
  filter methods other than 0, invalid bit-depth/colour-type pairs), so
  an undecodable PNG is refused at the gate instead of failing inside the
  row.
- `SANITIZER_VERSION` is now 3: icons proven by the older gate re-verify
  once and the sweep throttle forces one re-sweep. No action needed.

### 0.11.3

- **Icons are display-gated, not just sweep-gated.** The listing now
  reports an additive `icon_safe` verdict per app: the icon file is
  shown in the panel only when the CURRENT sanitiser proved those bytes
  — via a per-file registry (`sanitized-icons.json` in the plugin state
  dir, keyed by sanitiser version, size and mtime) — otherwise the row
  shows the built-in glyph and the shell never opens the file. A hostile
  retained icon can therefore no longer reach the decoder during a
  sweep throttle window, after an interrupted or capped sweep, or after
  a failed rewrite. The sweep throttle marker now names the sanitiser
  version and is stamped only after a sweep completes.
- **The enforcing QML expression is pinned by CI.** A harness case reads
  `AppRow.qml` from disk and fails when the `iconSafe === true` guard or
  the png→svg probe order is missing, so the gate cannot be silently
  regressed with every check green.

### 0.11.2

- **`Panel.qml` is cut into domain controllers.** 2,622 → 1,469 lines: the
  update-job, integrate/preview, row-update/force-quit, per-app source
  editor and python-install clusters move into five non-visual sibling
  components (`PanelJobs`, `PanelIntegrate`, `PanelUpdates`,
  `PanelSourceEditor`, `PanelPython`) — each a plain `Item` holding its
  cluster's processes and timers, taking the panel as an untyped
  `property var panel`, with every entry point still reachable through a
  one-line delegating function on `Panel.qml`. State and claims never
  leave the panel root.
- **Narration comments are purged.** ~520 comment lines of ticket
  references, history and restatement go; every constraint comment
  (delegate traps, bounded row meta, watchdog budgets, claim semantics)
  stays.
- **The property gate covers one-line instantiations.** Its depth check
  used to measure the whole line, so `Widget { id: w; panel: root }` on a
  single line escaped the gate entirely — coverage depended on code
  style. Depth is now measured per `;`-separated fragment, the five new
  controllers are registered in the gate's type map, and the fix is
  plant-proven in both directions.

### 0.11.1

- **The monoliths are split.** `Panel.qml` (3883 lines) extracts its eight
  card and row components — `AppRow`, `CardHeader`, `PreviewCard`,
  `IntegratePicker`, `SettingsCard`, `UpdateAllCard`, `ForceQuitCard`,
  `PythonDependencyCard` — every one at the repo root and declared in both
  QML gates; `cli.py` (2582 → 231 lines) becomes a dispatch facade over
  per-verb modules under `backend/omarchy_appimage/commands/`; `provider.py`
  (1197 → 59) becomes a composition root over `provider_*.py` and
  `install_writes.py`. No behaviour change; the security-gates scan now
  recurses, so split modules stay scanned. (#55–#57)
- **Integrating from a URL reports progress.** `--integrate <url> --json`
  emits progress documents — downloading (percent, or bytes when the server
  sends no length), verifying, installing — ahead of the unchanged result
  document, and the panel's status line follows the transfer instead of one
  static "Integrating…"; the 600 s watchdog and the interrupted-run
  self-heal are untouched. (#30 spec, #58–#60)
- **Launches match the monitor's scale.** A new `--exec-with-scale` runs an
  AppImage with `GDK_SCALE` derived from the focused monitor (one bounded
  `hyprctl` query, nearest-whole rounding, never-fail fallback, `exec`
  handover). Fresh and updated desktop entries and the panel's Launch
  button all route through it, so XWayland apps stop rendering 2× on
  scale-1 displays. (#31 spec, #32–#36)
- **The app list renders again.** The split shipped one delegate regression:
  this Qt never auto-initializes `required` delegate properties, so every
  row failed to instantiate and the panel drew an empty list. Delegate data
  is now assigned explicitly, a new `qml-no-required-prop` gate rule forbids
  the pattern outright, and the picker's preview card gets its `urgent`
  colour back.

### 0.11.0

- **The update verdict has one owner.** Every completed check — the
  manual `--list-updates` and the background `--fetch-updates` — writes
  one durable per-app record
  (`$XDG_CONFIG_HOME/io.github.glasschan.appimage/updates-state.json`):
  an entry present means a pending release is known, and it carries the
  release version and whether that release can be installed.
  `--list-installed --json` reports it per app as `pending_update` /
  `pending_version` / `pending_installable`, so the row marker, the bar
  badge and the Update button all read the same value on every 10 s poll
  and across a shell restart; an applied update — or one whose own
  availability check proves there is nothing newer — retires the entry,
  and a check that could not reach an app keeps its last verdict (issue
  #43's rule). Additive: `schema_version` stays 1. (#49 spec, #50)
- **A row's update status gets its own line.** The identity line carries
  the version and the running dot; the status line carries the pending
  release, `cannot verify` or the live job progress. Each is one bounded,
  elided `Text` assembled by `Model.rowIdentityMeta` /
  `Model.rowStatusMeta` through the panel's `root.metaText`, so the
  v0.9.1 rule — never a `Row` of separate texts — now applies to both
  lines. (#51)
- **Update all.** A header action applies every pending update after one
  consent card naming the apps and how many processes it would close:
  nothing is spawned until you accept, then each app gets its own
  background job with the same per-app claim the row button uses. An app
  with no pending release, or one whose source cannot prove its
  artifact, is never offered. (#52)
- **Retained icons are re-sanitised, not header-checked.** The janitor's
  throttled `<managed>/.icons` sweep now runs the full
  `icon.sanitize_icon` over every retained icon, atomically rewriting the
  sanitised bytes or removing the file, so an icon cached by a pre-v0.9.9
  install can no longer be decoded unbounded. The header-only
  `installed_icon_is_unsafe` check is gone. Security follow-up to the
  marketplace's Medium finding on #12226.
- **The announcement follows the record write.** `--fetch-updates` now
  writes the durable record before `notify-send`; a sweep whose write
  fails announces nothing and still exits 0, instead of repeating the
  same announcement on every cycle. (#53)

### 0.10.0

- **A check now says whether its update can be installed.** Every app in
  `--list-installed --json` / `--list-updates --json` carries
  `verification` (`sha256`, `zsync-sha1`, `size`, `none`) and
  `installable` (`true` / `false` / `null` until a check reaches a
  verdict). A source that cannot prove its artifact is reported as not
  installable instead of advertising an update the fetch must then
  refuse, and the panel row shows `cannot verify` with no badge and no
  update button. Additive: `schema_version` stays 1, the verification
  policy is unchanged.
- **One fetch path per publisher, with the policy as a parameter.**
  `describe()` (offline: candidate release, advertised version and size,
  verification method) and `fetch(destination, policy)` replaced the
  CLI's duplicate download/verify code. `strict` is every update; a
  non-GitHub URL pasted into `--integrate` fetches `reduced`; an unknown
  policy is an error, never a silent fallback. The preview now reports
  the method and policy it will actually use, and takes its destination
  from the install plan, so it cannot promise a file the install would
  not write.
- **Install is planned before it is committed.** A refusal (for example
  an image with no usable desktop entry) now writes nothing at all; the
  old order replaced the binary and wrote the icon before the check that
  could fail, which left a half-integrated install and an
  `AttributeError` behind.
- **One update per app at a time, enforced by the pipeline.** The claim
  (an exclusive `flock` on the app's job log) moved out of the panel's
  code into the update pipeline, so a terminal `--update` and the
  background job refuse a second start identically, and `--remove` is
  refused while that app's job runs.
- **A failed check forgets nothing.** `updates-state.json` is merged per
  app (entries are objects with `signature` + `installable`; legacy plain
  strings still read) instead of being rebuilt from only the apps this
  sweep could reach.
- **A listing scans once.** One process table and one mounts read answer
  every running question, so cost no longer grows with the number of
  installed apps.
- **Panel state has one owner.** Update-check and startup claims carry an
  owner and a lease (`lib/Model.js`), so a panel that closes mid-run no
  longer wedges background checks; a second operation is a quiet wait
  rather than `Backend call failed (list)`; an armed launch verdict lives
  in the store and settles from any later listing, even after the panel
  closed; and an error names its app and is only replaced by that app's
  next outcome.
- **Typos fail loudly.** Every verb validates its own option set: an
  undocumented option is `unknown option: '--bogus'`, usage on stderr,
  exit 2 — never a silently ignored token.

### 0.9.10

- The process-fixture test (`RealProcessTests`) no longer copies
  `/bin/sleep`. Ubuntu ships uutils coreutils, where `/bin/sleep` is a
  multicall binary that refuses any executable name it does not know
  (`Security violation: Requested utility ... does not match executable
  name`), so the copy exited 1 within 20 ms of exec — after the kernel
  had already recorded the temp path in `/proc/<pid>/exe`, which is the
  only thing the identity scan reads, so the scan came back empty and the
  suite went red on that platform alone. The fixture now copies the
  interpreter that runs the test and spawns it with `-c`, which dispatches
  on nothing, and `setUp` re-checks liveness right after exec and reports
  the child's exit code and stderr, so a platform that refuses the copy
  says so instead of failing as an empty scan. Test-only.

### 0.9.9

- Icons extracted from an AppImage are no longer installed (and therefore
  no longer decoded by the shared shell process) as raw provider bytes.
  New `backend/omarchy_appimage/icon.py` rebuilds a PNG from its painting
  chunks only — IHDR, PLTE, tRNS, IDAT, IEND — dropping every ancillary
  chunk (`zTXt`, `iTXt`, `tEXt`, `iCCP`, `eXIf`, …) whose inflated size
  libpng bounds per chunk but not in aggregate, and refuses a frame whose
  declared geometry exceeds 1024 px per side or 1 048 576 pixels, or
  whose IDAT does not inflate to exactly the declared byte count. SVG is
  refused when it carries a `<!doctype>`/`<!entity>`, is not rooted at
  `<svg>`, or declares dimensions that are not bounded pixel numbers
  (percentages and `em` are refused). The whole element tree is walked as
  well: `<image>`, `<script>`, `<style>`, `<filter>` and `fe*` primitives
  are refused (Qt renders an embedded raster at its *natural* size — a
  243 KB SVG carrying an 8000×8000 PNG took the decoder from 17 MB to
  276 MB in our measurement), and only same-document `href="#id"`
  references are accepted. Non-UTF-8 input is refused so the byte scans
  and the parser cannot disagree about the same bytes, and a
  `<?xml-stylesheet?>` instruction is refused with the other external-URI
  forms. The previous 8 MiB cap only bounded the stored bytes, not what
  the decoder expands them to.
- The PNG rebuild emits the spec's chunk order (`IHDR`, `PLTE`, `tRNS`,
  `IDAT…`, `IEND`) instead of the provider's, refuses a second `PLTE`/
  `tRNS` or a missing `IEND`, and bounds the palette and transparency
  table to what libpng accepts — otherwise libpng fails fatally and the
  user silently loses the icon.
- An icon installed by an older plugin version is no longer decoded
  forever: the throttled janitor pass now also sweeps `<managed>/.icons`
  and removes any PNG whose IHDR exceeds the bounds or any SVG larger
  than 512 KiB (`icon.installed_icon_is_unsafe`, a header-only read —
  never a full re-sanitise; v0.11.0 replaced that check with the full
  sanitiser). `provider.py` additionally unlinks the
  previous extension's icon when an update installs a different format.
- A refused candidate falls through to the next one, so an image that
  embeds only a hostile icon installs without an icon instead of failing.
- HTTPS requests no longer consult an environment proxy (`https_proxy`,
  `ALL_PROXY`, …). urllib's proxy branch sets `_tunnel_host` and rewrites
  the request host to the proxy, so the pinned connection would have
  TLS-verified the proxy's certificate while sending an origin-form
  request — a hostile proxy could have answered with arbitrary release
  metadata. `build_opener` now passes `ProxyHandler({})` and the
  connection refuses a tunnel outright. Found by our own adversarial
  review of the redirect fix, not by the marketplace.
- A deeply nested JSON release document now raises `NetworkError` instead
  of escaping as a `RecursionError` traceback, and every resolved address
  of a host is validated before the first socket is dialled (the previous
  loop validated per iteration and returned on the first success).
- The redirect-body drain now arms the socket with the remaining budget
  before each read, so a stalling hop cannot outrun the absolute deadline.

### 0.9.8

- The all-statuses redirect test now derives the status list from
  `urllib.request.HTTPRedirectHandler` itself instead of hardcoding
  (301, 302, 303, 307, 308), so a status added to the stdlib is covered
  automatically and a regression to an `http_error_302`-only hook fails
  for the aliased statuses. Test-only.

### 0.9.7

- Follow-up to 0.9.6: the bounded redirect-body drain now runs from
  `redirect_request` instead of an `http_error_302` override. CPython
  declares 301/303/307/308 as class-level aliases of the base
  `http_error_302` function, so an override never ran for those statuses
  and their intermediate bodies could still be drained unbounded.
  `redirect_request` is the hook every redirect status reaches; a test now
  covers all five statuses end to end.

### 0.9.6

- Marketplace review hardening: urllib drains each redirect's intermediate
  3xx body with an unbounded read before the plugin's response caps could
  apply, so the hardened transport now drains redirect bodies itself in
  bounded chunks (1 MiB cap, wall-clock deadline) and refuses to follow a
  hop whose body exceeds the cap. A normal small redirect still follows.

### 0.9.5

- An app integrated before 0.9.4 gets its version without waiting for a
  newer release: re-integrating the same URL is still a no-op install, but
  it now records the release tag the URL names on the already-installed app
  (`already-integrated` reports the new name/version). A leftover md5
  artifact in an old display name (`Terax (77efdf)`) is cleaned off at the
  same time — and the panel strips a hash-shaped suffix from a row's title
  even when a real version is now known, so a legacy install reads plainly.

### 0.9.4

- An AppImage that ships no `X-AppImage-Version` now gets the version it
  really is, instead of no version at all. Terax and OpenTypeless are
  examples of builds that embed no version anywhere, so integrating
  `.../releases/download/v0.9.0/Terax_0.9.0_amd64.AppImage` produced a row
  with the version missing even though the release tag was right there in
  the URL. The tag is now used as the app's version when the image itself
  states none (from the pasted URL, or from the release API for
  GitLab/Codeberg/Forgejo), and `--update` does the same with the tag of
  the release it just installed — which also repairs an app integrated by
  an older version of the plugin on its next update. An image that states
  its own version still wins, and nothing is invented when no tag is known.

### 0.9.3

- A row no longer shows its version twice and no longer shows a hash as
  its version. The installed desktop entry's name carries a ` (version)`
  suffix for the launcher, and the row's meta line already prints the
  version, so rows read `Escrcpy (3.3.1)` over `3.3.1 · running`; the
  title now drops that suffix. And for an AppImage that ships no
  `X-AppImage-Version`, GearLever's fallback used the first six hex
  characters of the file's md5 as the "version" — which is how a freshly
  integrated app ended up listed as `Terax (77efdf)`. That fallback is
  gone: an image without a version is listed plainly, and the panel keeps
  a parenthetical that belongs to the app's own name (e.g. `Foo (Fork)`).

### 0.9.2

- An integrate that was still running when the panel closed no longer
  sticks: closing the panel unloads its QML object, which kills the
  backend child mid-call, and the busy flag it left behind (the store
  outlives the panel) made every later integrate refuse with
  "Integrating…" on screen until the shell restarted. The flag is
  released whenever the panel opens, and the interrupted run now says so
  instead of vanishing. A killed `--integrate <url>` also skipped its
  temp-dir cleanup, so the janitor sweeps those partial downloads
  (`omarchy-integrate-*`) like it already swept update downloads.

### 0.9.1

- A row's meta line (version, the running dot, a pending release, a
  job's progress) stays inside its column: the fragments are one elided
  line now, so a long update label can no longer paint over the row's
  launch, settings and remove buttons.

### 0.9.0

- Updating a **running** app now asks first: the row's Update button
  names the app and how many processes will be closed, and starts
  nothing until you confirm (Enter confirms, Esc cancels). The app is
  closed when the job starts and again right before the new release
  replaces the old file, so a process relaunched during the download is
  closed too.
- `--kill-running` is the CLI half of that consent: on a terminal
  `--update` asks the same question, and a script gets `skipped-running`
  whose message names the flag. `--async` asks on a terminal too, before
  the job is spawned. `--force` keeps its meaning — replace the file
  while the app keeps running, close nothing.
- The app is only closed for an update that exists: the availability
  check now runs first, so `--update <id> --kill-running` on a current
  app answers `up-to-date` without touching a single process (and the
  document carries no `force_quit`, so the banner cannot claim a close).
- `--keep-both` + `--kill-running` closes nothing — the new file lands
  beside the running AppImage, whose path is never replaced.
- A target that survives the close (signal refused, or ignored past
  `SIGKILL`) refuses the replace: the job fails with an error naming the
  surviving pid(s) and the stage, instead of installing behind a live
  app. The record rides the `error` document as `force_quit`, and the
  banner distinguishes the `SIGKILL` case from a clean close.
- `running` and `running_pids` are computed by one rule (the same process
  scan, realpath-normalised on both sides, so a symlinked AppImages
  directory matches), and one listing scans once however many rows are
  running.
- The `running` column is right on real hosts again: the FUSE-mount
  lookup compared an absolute AppImage path against a `/proc/mounts`
  source field that only ever holds the basename, so it never matched.

### 0.8.0

- Updates run as **detached background jobs**: the row's Update button
  spawns `--update --async`, the panel stays responsive, several apps
  update in parallel, and a job survives closing the panel or restarting
  the shell — reopening shows live progress, an interrupted notice with
  a working retry, or the finished outcome. Job state is a small
  per-app document under `$XDG_STATE_HOME/io.github.glasschan.appimage/jobs/`;
  a janitor sweep expires settled documents (and their logs) after 24 h
  and removes orphaned partial downloads.
- The background checker announces job outcomes (updated / failed /
  interrupted) with desktop notifications.
- The row's Remove button is blocked while that row's update job is
  still running (the job installs over the AppImage it would delete).
- New CLI surface: `--update <target> --async` (job-started document),
  documented in `backend/CONTRACT.md` together with the job-document
  schema and the job liveness rule.

### 0.7.0

- Exec arguments are forwarded on launch: the backend reports each app's
  `exec_arguments` (e.g. `--no-sandbox %U`) and the panel passes the real
  flags to the AppImage, dropping the desktop field codes it has nothing
  to fill.
- The panel closes after launching an app, unless it is pinned — a pinned
  panel is a compact floating window that is meant to stay open.
- Stale integration records (a recorded app whose `.desktop` file is
  gone) are reported by `--list-installed` and can be removed by their
  desktop id; nothing is deleted automatically.
