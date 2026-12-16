.pragma library

// Engine-wide ThemeIcon cache: `.pragma library` gives the shell one module
// instance shared by every ThemeIcon (bar widget, rows, cards, panels).
//
// Raw bundled SVG text is cached per icon name so only the first ThemeIcon
// for a name performs a blocking FileView read; generated utf8 data URLs are
// memoized per (name, color, strokeWidth) so hover/recolor and repeated rows
// skip both string replacement and encodeURIComponent.
//
// A cached empty string records a missing/unreadable icon so later instances
// do not retry the same failing read.

var svgByName = ({})
var urlsByName = ({})

function hasName(name) {
  return Object.prototype.hasOwnProperty.call(svgByName, String(name || ""))
}

function svgFor(name) {
  var key = String(name || "")
  return hasName(key) ? svgByName[key] : null
}

function putSvg(name, text) {
  var key = String(name || "")
  var value = String(text === null || text === undefined ? "" : text)
  if (hasName(key) && svgByName[key] === value) return
  svgByName[key] = value
  delete urlsByName[key]
}

function iconSource(name, color, strokeWidth) {
  var key = String(name || "")
  if (!hasName(key)) return ""
  var svg = svgByName[key]
  if (svg === "") return ""
  var sw = Number(strokeWidth)
  var strokeKey = sw > 0 ? String(sw) : "0"
  var tint = String(color)
  var urls = urlsByName[key]
  if (!urls) {
    urls = ({})
    urlsByName[key] = urls
  }
  var urlKey = tint + "|" + strokeKey
  if (Object.prototype.hasOwnProperty.call(urls, urlKey)) return urls[urlKey]
  var out = svg.replace(/currentColor/g, tint)
  if (sw > 0) {
    out = out.replace(/stroke-width="[0-9.]+"/g,
      'stroke-width="' + sw + '"')
  }
  var url = "data:image/svg+xml;utf8," + encodeURIComponent(out)
  urls[urlKey] = url
  return url
}
