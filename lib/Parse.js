.pragma library

// Tolerant backend-document parser shared by Model.parseDocument and
// Backend.parseJson (single source; no duplicated recovery rules).
//
// stdout may hold NDJSON progress documents ahead of the result. Strict
// whole-text first, then per line where the LAST valid document wins (a
// stray trailing line cannot erase an earlier result), then recover the
// outermost {…}/[…]. A document with a non-empty `event` key is never a
// result, so a progress-only stream is a failure.

// A progress-event document is never a result, however the stream shaped it.
function isEventDocument(doc) {
  return doc !== null && typeof doc === "object" && !Array.isArray(doc)
    && typeof doc.event === "string" && doc.event !== ""
}

// Returns { ok, doc, error }. `doc` is an object or array when ok is true.
function parseDocument(text) {
  var raw = String(text || "").trim()
  if (raw === "") return { ok: false, doc: null, error: "Empty backend response" }
  var doc = null
  try { doc = JSON.parse(raw) } catch (e) { doc = null }
  if (isEventDocument(doc)) {
    // A progress event that parsed whole: never a result; the line pass and
    // recovery below still get their chance.
    doc = null
  }
  if (doc === null) {
    var lines = raw.split("\n")
    if (lines.length > 1) {
      // Once any complete line parsed as JSON (even one skipped as a
      // progress event), the whole-text recovery below must not resurrect
      // a skipped event as the result.
      var sawLineDocument = false
      for (var i = 0; i < lines.length; i++) {
        var line = lines[i].trim()
        if (line === "") continue
        var candidate = null
        try { candidate = JSON.parse(line) } catch (e2) { /* progress or stray line */ }
        if (candidate !== null) sawLineDocument = true
        // An event document is skipped so a progress-only stream stays a
        // parse failure; a failed line never overwrites the accumulator
        // ("last valid document wins", not "last line wins").
        if (isEventDocument(candidate)) continue
        if (candidate !== null) doc = candidate
      }
      if (doc === null && sawLineDocument) {
        return { ok: false, doc: null, error: "Backend response was not JSON" }
      }
    }
  }
  if (doc === null) {
    var start = raw.indexOf("{")
    var startArray = raw.indexOf("[")
    if (startArray !== -1 && (start === -1 || startArray < start)) start = startArray
    var end = raw.lastIndexOf("}")
    var endArray = raw.lastIndexOf("]")
    if (endArray !== -1 && endArray > end) end = endArray
    if (start >= 0 && end > start) {
      try { doc = JSON.parse(raw.substring(start, end + 1)) } catch (e2) { doc = null }
      // Legacy recovery cannot resurrect a progress event: with no other
      // valid document anywhere in the stream, the verdict stays a failure.
      if (isEventDocument(doc)) doc = null
    }
  }
  if (doc === null || typeof doc !== "object") {
    return { ok: false, doc: null, error: "Backend response was not JSON" }
  }
  return { ok: true, doc: doc, error: "" }
}
