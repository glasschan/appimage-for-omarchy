// Shared harness core: loads the QML library scripts (lib/*.js) the way QML
// exposes them, owns the PASS/FAIL printer and its failure tally, reads the
// frozen e2e captures, and parses the fixtures more than one case module
// needs. Nothing here touches the store: the fixtures are pure parse results.
import { readFileSync } from "node:fs"
import { dirname, resolve } from "node:path"
import vm from "node:vm"

const IMPORT_LINE = /^\.import\s+["']([^"']+)["']\s+as\s+([A-Za-z_$][\w$]*)\s*$/gm

export const load = (path, cache = new Map()) => {
  const filename = resolve(path)
  if (cache.has(filename)) return cache.get(filename)
  // .pragma library is QML-only; strip the pragma line and run the rest in
  // a sandbox so top-level function/var declarations land on the sandbox
  // object, mirroring how QML exposes a library script's members. QML's
  // `.import "X.js" as X` declarations are resolved relative to this script
  // and exposed in the sandbox under their alias.
  let src = readFileSync(filename, "utf8")
  const imports = []
  src = src.replace(IMPORT_LINE, (_match, target, alias) => {
    imports.push([target, alias])
    return ""
  })
  src = src.replace(/^\.pragma library\s*/m, "")
  const sandbox = {}
  cache.set(filename, sandbox)
  for (const [target, alias] of imports) {
    sandbox[alias] = load(resolve(dirname(filename), target), cache)
  }
  vm.runInNewContext(src, sandbox, { filename })
  return sandbox
}

export const Model = load(new URL("../../lib/Model.js", import.meta.url).pathname)
export const Backend = load(new URL("../../lib/Backend.js", import.meta.url).pathname)
export const JobDocs = load(new URL("../../lib/JobDocs.js", import.meta.url).pathname)

export const cap = (f) => readFileSync(new URL("../captures/" + f, import.meta.url), "utf8")

let failures = 0
export const check = (name, cond, detail) => {
  if (cond) console.log("PASS " + name)
  else { failures++; console.log("FAIL " + name + (detail ? " — " + detail : "")) }
}
export const failureCount = () => failures

// The frozen neovim listing and the two-app update sweep are each read by
// more than one case module, so they are parsed once here.
export const list = Model.parseListJson(cap("list.json"))
export const updates = Model.parseUpdatesJson(cap("updates.json"))
