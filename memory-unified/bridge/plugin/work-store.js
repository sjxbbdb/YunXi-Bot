import { validNotice } from "./work-notice.js"
import { validTable } from "./table.js"
import { validDocument, validSheetPlan } from "./document.js"
import fs from "node:fs"
import path from "node:path"
import { randomUUID } from "node:crypto"
import { title } from "./work-source.js"
import { validAgenda, validCopy } from "./agenda.js"
import { safeRow, digest, summary } from "./receipts.js"

// Independent, replaceable work checkpoint. Never append tool traces or private messages to Rust's ledger.
const states = new Set([
  "running",
  "cancelling",
  "cancelled",
  "unknown",
  "done",
  "failed",
  "partial",
  "unverified",
])
const hash = (x) => typeof x === "string" && /^[\da-f]{64}$/.test(x)
// Keep positions even for failed or held tasks, so “previous” can never
// skip silently to an older success. No raw request, excerpt or prompt here.
const limit = 12
const terminal = new Set([...states].filter((s) => !["running", "cancelling"].includes(s)))
const kinds = new Set(["agenda", "list", "document", "table", "other"])
const fields = (v, names) =>
  v &&
  typeof v === "object" &&
  !Array.isArray(v) &&
  Object.keys(v).length === names.length &&
  names.every((k) => Object.hasOwn(v, k))
const possibleTime = (t) => Number.isSafeInteger(t) && t > 0 && Number.isFinite(new Date(t).getTime())
const validId = (id) => typeof id === "string" && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(id)
function validFact(f, kind) {
  if (kind === "table") return validTable(f)
  if (kind === "document") return validDocument(f)
  // Gap receipts contain no event titles or organizers. Existing conflict
  // snapshots keep their closed set of fields, including in older history.
  if (kind === "agenda" && f?.availability)
    return (
      fields(f, ["kind", "source", "hash", "window", "availability"]) &&
      fields(f.window, ["start", "end", "date", "part", "zone", ...(f.source === "ics" ? ["busy"] : [])]) &&
      validAgenda(f)
    )
  if (kind === "agenda")
    return (
      validAgenda(f) &&
      fields(f, [
        "kind",
        "source",
        "hash",
        "window",
        "events",
        "allDay",
        "unavailable",
        "truncated",
        "count",
        "conflicts",
        "minutes",
        "pair",
      ]) &&
      fields(f.window, ["start", "end", "date", "part", "zone"]) &&
      f.events.every((e) => fields(e, ["title", "organizer", "start", "end", "from", "to"]))
    )
  if (
    !fields(f, ["name", "ordinal", "hash", "row"]) ||
    !hash(f.hash) ||
    typeof f.name !== "string" ||
    !title.test(f.name) ||
    !Number.isSafeInteger(f.ordinal) ||
    f.ordinal < 1 ||
    f.ordinal > 2000 ||
    !fields(f.row, ["item", "code", "qty"])
  )
    return false
  const row = safeRow(f.row)
  return !!row && row.code === f.row.code
}
function archive(r) {
  if (!terminal.has(r.status)) throw Error("unfinished receipt")
  const kind = r.kind ?? (r.fact ? "list" : "other")
  const entry = { at: r.at, kind, status: r.delivered ? r.status : "held" }
  if (!r.delivered && r.workId) entry.waitingFor = r.workId
  if (entry.status === "done") entry.fact = r.fact
  return entry
}
function validateEarlier(s) {
  if (s.draft !== undefined && (!s.current || !fields(s.draft, ["letter", "time", "style"]) ||
      !hash(s.draft.letter) || !hash(s.draft.time) || !["draft", "short", "formal"].includes(s.draft.style)))
    throw Error("invalid draft reference")
  const earlier = s.earlier === undefined ? [] : s.earlier
  if (!Array.isArray(earlier) || earlier.length > limit) throw Error("invalid history")
  if (
    s.focus !== undefined &&
    (!Number.isSafeInteger(s.focus) ||
      s.focus < 0 ||
      s.focus > earlier.length ||
      earlier[s.focus - 1]?.status === "held")
  )
    throw Error("invalid focus")
  // Keep the exact set of offered receipts across restart. A new job or
  // a changed focus drops the selection before indices can shift.
  if (s.choices !== undefined) {
    const entries = [s.current, ...earlier]
    if (s.focus !== 0 || !Array.isArray(s.choices) || s.choices.length < 2 ||
        s.choices.length > entries.length || s.choices.some((index, i) =>
          !Number.isSafeInteger(index) || !entries[index] ||
          (i > 0 && index <= s.choices[i - 1]) ||
          entries[index].status === "held" || entries[index].delivered === false))
      throw Error("invalid history choices")
  }
  const waiting = new Set()
  for (const r of earlier) {
    const keys = ["status", "at", "kind"]
    if (!possibleTime(r?.at) || !kinds.has(r.kind) || !(r.status === "held" || terminal.has(r.status)))
      throw Error("invalid historical status")
    if (r.status === "done") {
      if (r.kind === "other" || !validFact(r.fact, r.kind)) throw Error("invalid historical fact")
      keys.push("fact")
    } else if (r.status === "held" && r.waitingFor !== undefined) {
      if (!validId(r.waitingFor) || waiting.has(r.waitingFor)) throw Error("invalid held reference")
      waiting.add(r.waitingFor)
      keys.push("waitingFor")
    }
    if (!fields(r, keys)) throw Error("unexpected historical fields")
  }
}
function validate(s, owner, allowItem = false) {
  if (
    s?.version !== 1 ||
    s.owner !== owner ||
    !Array.isArray(s.requests) ||
    s.requests.length > 256 ||
    s.requests.some((k) => !hash(k)) ||
    (!s.current &&
      !(
        s.current === null &&
        typeof s.quiet === "boolean" &&
        fields(s, ["version", "owner", "requests", "current", "quiet"])
      ))
  )
    throw Error("invalid work checkpoint")
  const r = s.current
  if (r === null) return s
  // An item is a locator on a delivered document. It cannot create a job,
  // carry free text or grant an operating-system notification.
  if (r.sheetItem !== undefined && (!allowItem ||
      !fields(r, ["at", "kind", "status", "fact", "delivered", "held", "label", "reply", "sheetItem"]) ||
      r.status !== "done" || r.kind !== "document" || !r.delivered || r.held ||
      !r.fact?.sheet?.id || r.label !== "待办跟进" || !Number.isSafeInteger(r.sheetItem) ||
      r.sheetItem < 1 || r.sheetItem > r.fact.sheet.shown)) throw Error("invalid checklist item")
  if (r.workId !== undefined && !validId(r.workId)) throw Error("invalid job id")
  if (
    !states.has(r.status) ||
    typeof r.label !== "string" ||
    r.label.length > 150 ||
    typeof r.reply !== "string" ||
    r.reply.length > 600 ||
    !possibleTime(r.at) ||
    typeof r.held !== "boolean" ||
    typeof r.delivered !== "boolean"
  )
    throw Error("invalid receipt")
  if (r.kind !== undefined && !["agenda", "document", "table"].includes(r.kind)) throw Error("unknown receipt kind")
  if (r.gapQuery !== undefined || r.retryGap !== undefined) {
    const retry = r.retryGap !== undefined
    const q = retry ? r.retryGap : r.gapQuery, w = q?.window, a = q?.availability
    const copy = retry && q?.source === "ics"
    const validState = retry
      ? r.gapQuery === undefined && (["failed", "unverified", "unknown"].includes(r.status) ||
          (r.status === "running" && !r.delivered))
      : r.status === "unverified"
    if (r.kind !== "agenda" || !validState || !validId(r.workId) ||
        !fields(q, ["source", "window", "availability", ...(copy ? ["hash"] : [])]) ||
        (copy ? !validCopy(q) : !["demo", "export"].includes(q.source)) ||
        !fields(w, ["date", "part", "zone", ...(copy ? ["busy"] : [])]) || typeof w.date !== "string" ||
        !/^\d{4}-\d\d-\d\d$/.test(w.date) || new Date(w.date).toISOString().slice(0, 10) !== w.date ||
        !["全天", "凌晨", "早上", "上午", "中午", "下午", "晚上"].includes(w.part) ||
        typeof w.zone !== "string" || !w.zone || w.zone.length > 70 ||
        !fields(a, ["minutes", "lower"]) || !Number.isInteger(a.minutes) || a.minutes < 1 || a.minutes > 1440 ||
        !Number.isInteger(a.lower) || a.lower < 0 || a.lower >= 1440) throw Error("invalid gap request")
    new Intl.DateTimeFormat("zh-CN", { timeZone: w.zone })
  }
  if (r.sheetPlan !== undefined) {
    const p = r.sheetPlan
    if (r.kind !== "document" || !validId(r.workId) || !validSheetPlan(p) ||
        r.label !== p.name + " · 待办清单" || !["running", "cancelling", "unknown"].includes(r.status) ||
        (r.status !== "unknown" && r.delivered)) throw Error("invalid checklist request")
  }
  if (r.checkedSheet !== undefined) {
    const p = r.sheetPlan, f = r.checkedSheet
    if (!p || r.status !== "running" || !validDocument(f) || !f.sheet?.id ||
        f.name !== p.name || f.hash !== p.original || f.sheet.sort !== p.sheet.sort ||
        f.sheet.hideDone !== p.sheet.hideDone) throw Error("invalid pending export")
  }
  if (r.lastSpoken !== undefined) {
    const previous = r.lastSpoken
    if (
      !previous?.delivered ||
      previous.reminder !== undefined ||
      previous.pendingReport !== undefined ||
      previous.lastSpoken !== undefined ||
      ["running", "cancelling"].includes(previous.status)
    )
      throw Error("invalid reported result")
    validate({ ...s, current: previous }, owner, true)
  }
  if (r.pendingReport !== undefined) {
    const p = r.pendingReport
    if (r.reminder !== undefined || !p || p.delivered !== false || !terminal.has(p.status) ||
        !validId(p.workId) || p.workId === r.workId || p.lastSpoken !== undefined ||
        p.reminder !== undefined || p.pendingReport !== undefined)
      throw Error("invalid undelivered result")
    validate({ ...s, current: p }, owner)
  }
  if (r.reminder !== undefined) {
    const m = r.reminder
    if (
      !m ||
      (m.system !== undefined && (!validNotice(m.system) || !validId(m.system.workId) ||
        m.system.workId !== (m.subject ?? r).workId)) ||
      (m.deferred !== undefined && typeof m.deferred !== "boolean") ||
      !Number.isSafeInteger(m.at) ||
      m.at <= 0 ||
      typeof m.zone !== "string" ||
      m.zone.length > 70 ||
      typeof m.label !== "string" ||
      !/^\d{4}-\d{2}-\d{2} \d\d:\d\d$/.test(m.label)
    )
      throw Error("invalid reminder")
    if (m.subject !== null) {
      if (
        !m.subject ||
        m.subject.reminder !== undefined ||
        m.subject.pendingReport !== undefined ||
        m.subject.lastSpoken !== undefined ||
        ["running", "cancelling"].includes(m.subject.status)
      )
        throw Error("invalid reminder source")
      validate({ ...s, current: m.subject }, owner, true)
    }
  }
  if (r.status === "done") {
    if (!validFact(r.fact, r.kind) || r.reply !== summary(r.fact)) throw Error("invalid evidence")
  } else if (r.fact) throw Error("unexpected evidence")
  return s
}
export function workStore(home, parentId) {
  const work = path.join(home, "work")
  const owner = digest(parentId)
  const folder = path.join(work, "yunxi-receipts")
  const file = path.join(folder, owner + ".json")
  for (const dir of [work, folder]) {
    if (!fs.existsSync(dir)) fs.mkdirSync(dir, { mode: 0o700 })
    if (!fs.lstatSync(dir).isDirectory()) throw Error("unexpected work path")
  }
  function read() {
    let st
    try {
      st = fs.lstatSync(file)
    } catch (e) {
      if (e.code === "ENOENT") return null
      throw e
    }
    if (!st.isFile() || st.size > 65536 || st.nlink !== 1) throw Error("invalid work checkpoint")
    const data = JSON.parse(fs.readFileSync(file, "utf8"))
    if (digest(JSON.stringify(data.value)) !== data.check) throw Error("corrupt work checkpoint")
    validateEarlier(data.value)
    return validate(data.value, owner)
  }
  let data = read()
  return {
    get current() {
      return data?.current
    },
    get quiet() {
      return data?.current?.held ?? data?.quiet ?? false
    },
    // A quiet request can predate the first job. It has no fabricated outcome.
    setQuiet(quiet, key) {
      if (data?.current || typeof quiet !== "boolean") throw Error("invalid empty work preference")
      write(null, key, false, undefined, quiet)
    },
    seen(key) {
      return Boolean(key && data?.requests.includes(digest(key)))
    },
    // An idle or already pending stop still consumes its request ID.
    // Preserve the selected history item and any existing quiet preference.
    rememberRequest(key) {
      write(data?.current ?? null, key, false, data?.focus, data?.quiet ?? false, data?.choices)
    },
    get earlier() {
      return data?.earlier ?? []
    },
    get choices() {
      return data?.choices
    },
    // Pin the two delivered receipts, never the letter or the rendered reply.
    get draft() {
      return data?.draft
    },
    setDraft(draft, key) {
      write(data.current, key, false, data.focus, undefined, data.choices, draft)
    },
    get focus() {
      return data?.focus
    },
    // A selected record survives a relaunch. A new result, pause or
    // reminder changes the subject and clears it in the very same write.
    select(focus, choices, key) {
      if (!data?.current || (!key && focus === data.focus && choices === data.choices)) return
      // A retry must neither speak twice nor move a newer selection back.
      write(data.current, key, false, focus, undefined, choices)
    },
    save(record, key, begin = false, preserveFocus = false) {
      write(record, key, begin, preserveFocus ? data?.focus : undefined, undefined,
        preserveFocus ? data?.choices : undefined)
    },
  }
  function write(record, key, begin, focus, quiet, choices, draft = data?.draft) {
    const requests = [...(data?.requests ?? [])]
    if (key) requests.push(digest(key))
    const earlier = [...(data?.earlier ?? [])]
    if (begin) {
      if (record.status !== "running" || !key) throw Error("invalid job transition")
      if (data?.current) earlier.unshift(archive(data.current))
      if (earlier.length > limit) earlier.pop()
    }
    // A deferred result can be released after other work has begun.
    // Only the matching deferred slot can acquire that delivered fact.
    const said = record?.lastSpoken
    const waiting = data?.current?.reminder?.subject ?? data?.current?.pendingReport
    if (said?.workId && said.delivered && waiting?.workId === said.workId) {
      const slot = earlier.findIndex((e) => e.waitingFor === said.workId)
      if (slot !== -1) earlier[slot] = archive(said)
    }
    const value = validate(
      {
        version: 1,
        owner,
        ...(record === null ? { current: null, quiet } : { current: { ...record } }),
        requests: requests.slice(-256),
        ...(earlier.length ? { earlier } : {}),
        ...(focus !== undefined ? { focus } : {}),
        ...(choices !== undefined ? { choices } : {}),
        ...(draft ? { draft } : {}),
      },
      owner,
    )
    validateEarlier(value)
    const serialize = () => JSON.stringify({ value, check: digest(JSON.stringify(value)) })
    let buffer = serialize()
    // Protect the current receipt, reminder and replay window first.
    while (Buffer.byteLength(buffer) > 65536 && earlier.length && focus === undefined) {
      earlier.pop()
      buffer = serialize()
    }
    if (Buffer.byteLength(buffer) > 65536) throw Error("checkpoint too large")
    const tmp = file + "." + randomUUID() + ".tmp"
    const fd = fs.openSync(tmp, "wx", 0o600)
    try {
      try {
        fs.writeFileSync(fd, buffer)
        fs.fsyncSync(fd)
      } finally {
        fs.closeSync(fd)
      }
      fs.renameSync(tmp, file)
      const dir = fs.openSync(folder, "r")
      try {
        fs.fsyncSync(dir)
      } finally {
        fs.closeSync(dir)
      }
      data = value
    } catch (e) {
      try {
        fs.unlinkSync(tmp)
      } catch {}
      throw e
    }
  }
}
