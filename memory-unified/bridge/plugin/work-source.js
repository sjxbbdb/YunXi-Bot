// Only an explicitly shared work directory can supply evidence. Never open paths returned by a model.
import fs from "node:fs"
import path from "node:path"
import { createHash, randomUUID } from "node:crypto"

export const digest = (value) => createHash("sha256").update(value).digest("hex")
export const title = /^(?![.])[\p{L}\p{N}_-][\p{L}\p{N}_. -]{0,79}\.json$/iu

export const limits = { maxFileBytes: 256 * 1024, maxRows: 2000 }
export function checkedDir(dir) {
  const stat = fs.lstatSync(dir)
  if (!stat.isDirectory()) throw Error("not a work directory")
  return stat
}

const same = (a, b) => a.dev === b.dev && a.ino === b.ino
export const documentTitle = /^[\p{L}\p{N}_-][\p{L}\p{N}_. （）()-]{0,79}\.(?:md|markdown|txt)$/iu

export function readSource(dir, name, exact = false) {
  if (!title.test(name)) throw Error("invalid filename")
  const { hash, text } = readText(dir, name, exact)
  return { hash, records: JSON.parse(text) }
}

export const mailTitle = /^[\p{L}\p{N}_-][\p{L}\p{N}_. （）()-]{0,79}\.eml$/iu

export function readMail(dir, name) {
  if (!mailTitle.test(name)) throw Error("invalid filename")
  return readText(dir, name, true)
}

export function publishMail(dir, name, bytes) {
  if (!mailTitle.test(name)) throw Error("invalid filename")
  return publishCopy(dir, name, bytes)
}

export function readDocument(dir, name) {
  if (!documentTitle.test(name)) throw Error("invalid filename")
  return readText(dir, name, true)
}

function readText(dir, name, exact = false) {
  if (name !== path.basename(name)) throw Error("invalid filename")
  const work = checkedDir(path.dirname(dir))
  const inbox = checkedDir(dir)
  if (exact && !fs.readdirSync(dir).includes(name)) throw Error("no exact file")
  const leaf = path.join(dir, name)
  if (!fs.lstatSync(leaf).isFile()) throw Error("invalid file")
  const fd = fs.openSync(
    path.join(dir, name),
    fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK,
  )
  try {
    const stat = fs.fstatSync(fd)
    if (!stat.isFile() || stat.nlink !== 1 || stat.size > limits.maxFileBytes)
      throw Error("invalid input file")
    const buf = Buffer.alloc(stat.size + 1)
    const n = fs.readSync(fd, buf, 0, buf.length, 0)
    if (n !== stat.size) throw Error("source changed")
    const bytes = buf.subarray(0, n)
    const after = fs.fstatSync(fd)
    if (
      after.nlink !== 1 ||
      after.size !== stat.size ||
      after.ctimeMs !== stat.ctimeMs ||
      !same(stat, fs.lstatSync(leaf)) ||
      !same(inbox, checkedDir(dir)) ||
      !same(work, checkedDir(path.dirname(dir)))
    )
      throw Error("source changed")
    return { hash: digest(bytes), text: new TextDecoder("utf-8", { fatal: true }).decode(bytes) }
  } finally {
    fs.closeSync(fd)
  }
}

// Publish a complete local text file without replacing another version. Input and
// output names come from separate allowlists, not from a worker response.
export function publishText(dir, name, bytes) {
  if (!documentTitle.test(name)) throw Error("invalid")
  return publishCopy(dir, name, bytes)
}

export function publishList(dir, name, bytes) {
  if (!title.test(name)) throw Error("invalid")
  return publishCopy(dir, name, bytes)
}

function publishCopy(dir, name, bytes) {
  if (!Buffer.isBuffer(bytes) || bytes.length > limits.maxFileBytes) throw Error("invalid")
  const file = path.join(dir, name)
  const work = checkedDir(path.dirname(dir))
  if (!fs.existsSync(dir)) fs.mkdirSync(dir, { mode: 0o700 })
  const folder = checkedDir(dir)
  const verify = () => {
    const now = checkedDir(dir),
      parent = checkedDir(path.dirname(dir))
    if (
      parent.dev !== work.dev ||
      parent.ino !== work.ino ||
      now.dev !== folder.dev ||
      now.ino !== folder.ino
    )
      throw Error("moved")
  }
  verify()
  if (!fs.existsSync(file)) {
    // A competing creator cannot be overwritten. The visible target
    // appears in one step and only after its complete contents are on disk.
    const tmp = path.join(dir, ".draft-" + randomUUID())
    const fd = fs.openSync(tmp, "wx", 0o600)
    try {
      try {
        fs.writeFileSync(fd, bytes)
        fs.fsyncSync(fd)
      } finally {
        fs.closeSync(fd)
      }
      verify()
      fs.linkSync(tmp, file)
    } finally {
      verify()
      fs.unlinkSync(tmp)
    }
  }
  verify()
  const hash = digest(bytes)
  if (readText(dir, name, true).hash !== hash) throw Error("not published")
  return hash
}

export function parseNumber(s) {
  if (/^\d{1,4}$/.test(s)) return Number(s)
  if (!/^[一二三四五六七八九十两]{1,3}$/.test(s)) return NaN
  const digits = "零一二三四五六七八九"
  s = s.replace("两", "二")
  if (s.length === 1 && s !== "十") return digits.indexOf(s)
  const m = /^([一二三四五六七八九]?)十([一二三四五六七八九]?)$/.exec(s)
  return m ? (m[1] ? digits.indexOf(m[1]) : 1) * 10 + (m[2] ? digits.indexOf(m[2]) : 0) : NaN
}
