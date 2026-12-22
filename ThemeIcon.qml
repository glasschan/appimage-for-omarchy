import QtQuick
import Quickshell.Io
import "lib/ThemeIconCache.js" as ThemeIconCache

// Tabler icon (icons/<name>.svg, MIT, see icons/LICENSE-TABLER.md) drawn in
// any theme color.
//
// Qt's SVG rasterizer paints `currentColor` as black and has no hook to hand
// it the surrounding QML color, so the bundled file is read at runtime
// (FileView, blocking, icons are a few hundred bytes each), `currentColor`
// is swapped for `color`, and the result is fed to a plain Image as a utf8
// data URL. The icon stays vector until rasterization at `size * sourceScale`
// and re-tints whenever the bound color changes.
//
// MF15: the raw SVG text is cached engine-wide by icon name in
// lib/ThemeIconCache.js, and the generated data URL is memoized per
// (name, color, strokeWidth). Only the first ThemeIcon for a name touches
// FileView at all; later instances (and every hover/recolor) are cache hits.
//
// `strokeWidth` optionally overrides the SVG's stroke-width (tabler ships 2 on
// a 24-unit canvas); 1.5 to 1.75 reads better below ~20px.
Item {
  id: root

  // Tabler icon name, i.e. icons/<name>.svg.
  property string name: ""
  // Stroke color; bind it to the theme or state color the icon must follow.
  property color color: "#000000"
  // Painted canvas size. Tabler art fills the box edge to edge.
  property real size: 16
  // Stroke width on the SVG's 24-unit canvas; values <= 0 keep the file's.
  property real strokeWidth: 0
  // Rasterization scale over the painted size.
  property real sourceScale: 2

  // Raw SVG text (empty until the first read).
  property string svgText: ""

  // Set only while a cache miss needs the FileView; a cache hit leaves path
  // empty so no per-instance blocking read happens.
  property bool _needsRead: false

  implicitWidth: size
  implicitHeight: size

  FileView {
    id: file
    path: root._needsRead
      ? Qt.resolvedUrl("icons/" + root.name + ".svg")
      : ""
    // Synchronous first read: the bar widget loads at login and must not flash
    // an empty slot while a tiny file loads.
    blockLoading: true
    watchChanges: false
    printErrors: false
  }

  // Public reload(): force a fresh FileView read for this icon, updating the
  // shared cache (and invalidating its data URLs). Normal construction and
  // name changes use the engine-wide cache instead.
  function reload() {
    loadSvg(true)
  }

  function loadSvg(force) {
    var iconName = String(root.name || "")
    if (!force) {
      var cached = ThemeIconCache.svgFor(iconName)
      if (cached !== null) {
        svgText = cached
        _needsRead = false
        return
      }
    }
    _needsRead = true
    var raw = file.text()
    ThemeIconCache.putSvg(iconName, raw)
    svgText = raw
    _needsRead = false
  }

  onNameChanged: loadSvg(false)
  Component.onCompleted: loadSvg(false)

  // Qt's SVG renderer drops strokes whose color is an 8-digit ARGB hex or
  // rgba() string, so an alpha-tinted icon paints nothing. Tint the SVG with
  // an opaque RGB hex and carry the color's alpha on the Image instead.
  readonly property string tintHex: {
    var c = root.color
    function hex(v) {
      var n = Math.round(Math.max(0, Math.min(1, Number(v))) * 255)
      return (n < 16 ? "0" : "") + n.toString(16)
    }
    return "#" + hex(c.r) + hex(c.g) + hex(c.b)
  }

  readonly property real tintAlpha: {
    var a = Number(root.color.a)
    return isFinite(a) ? Math.max(0, Math.min(1, a)) : 1
  }

  readonly property string iconSource: {
    // svgText is the binding's completion signal; the cache owns the encode.
    if (svgText === "") return ""
    return ThemeIconCache.iconSource(root.name, root.tintHex, root.strokeWidth)
  }

  Image {
    anchors.fill: parent
    fillMode: Image.PreserveAspectFit
    opacity: root.tintAlpha
    source: root.iconSource
    sourceSize.width: Math.max(1, Math.ceil(root.width * root.sourceScale))
    sourceSize.height: Math.max(1, Math.ceil(root.height * root.sourceScale))
    mipmap: true
  }
}
