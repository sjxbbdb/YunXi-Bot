// Only an owner's explicit request can create a new, private text export.
// Worker line numbers are evidence to check, never file names or file content.
import path from "node:path"
import { digest, limits, readDocument, publishText, parseNumber } from "./work-source.js"
import { meetingRows } from "./meeting-rows.js"

const help = "请指定一份共享纪要，例如「把《周会纪要.md》整理成待办清单」。没有改动文件。"
const exact = (v, names) =>
  v &&
  typeof v === "object" &&
  !Array.isArray(v) &&
  Object.keys(v).length === names.length &&
  names.every((k) => Object.hasOwn(v, k))
const flags = (s) => typeof s?.sort === "boolean" && typeof s.hideDone === "boolean"
export const sheetOptions = (s) => exact(s, ["sort", "hideDone"]) && flags(s)
export function validSheet(s) {
  return !!(
    exact(s, ["v", "sort", "hideDone", "count", "shown", "pending", "id"]) &&
    s.v === 1 &&
    flags(s) &&
    [s.count, s.shown, s.pending].every((n) => Number.isSafeInteger(n) && !Object.is(n, -0) && n >= 0) &&
    s.count <= limits.maxRows &&
    s.shown <= s.count &&
    (s.hideDone || s.shown === s.count) &&
    s.pending <= s.shown &&
    (s.count === 0 ? s.id === "" : typeof s.id === "string" && /^[0-9a-f]{64}$/.test(s.id))
  )
}
export function reviseSheet(body, prior) {
  if (body.length > 240 || /[\r\n]/.test(body)) return null
  const tokens = body
    .replace(/^(?:再|那就|然后|改成|改为|重新)/, "")
    .replace(/吧$/, "")
    .split(/(?:[，,、。 ]+|并且|然后|同时|并|再)+/u)
    .filter(Boolean)
  if (!tokens.length || tokens.length > 2) return null
  const changes = {}
  for (const t of tokens) {
    if (
      !Object.hasOwn(changes, "sort") &&
      /^按(?:照)?(?:截止日(?:期)?|截止时间|到期日|期限)(?:排(?:一下|序|一排)?|从早到晚排(?:序)?)$/.test(t)
    )
      changes.sort = true
    else if (!Object.hasOwn(changes, "sort") && /^(?:恢复原顺序|按原文顺序(?:排|排序)?)$/.test(t))
      changes.sort = false
    else if (
      !Object.hasOwn(changes, "hideDone") &&
      /^(?:(?:把)?已完成(?:的|项|的事项)?(?:去掉|剔除|过滤掉|隐藏)|(?:去掉|剔除|过滤|隐藏)已完成(?:的|项|的事项)?)$/.test(
        t,
      )
    )
      changes.hideDone = true
    else if (!Object.hasOwn(changes, "hideDone") && /^(?:保留|显示|恢复)已完成(?:的|项|的事项)?$/.test(t))
      changes.hideDone = false
    else return null
  }
  return { sort: prior?.sort ?? false, hideDone: prior?.hideDone ?? false, ...changes }
}
export function sheetRequest(body, prior, unwrap, allowed) {
  if (body.length > 240 || /[\r\n]/.test(body)) return null
  const change = reviseSheet(body, prior?.sheet)
  if (change) {
    if (!prior?.sheet) return { error: "还没确定要改哪份待办清单。" + help }
    return { name: prior.name, original: prior.hash, sheet: change }
  }
  const kind = "(?:待办(?:事项)?清单|行动项清单|待办表)"
  const parts =
    body.match(
      new RegExp("^(?:把|将)\\s*(.+?)\\s*(?:整理成|做成|转成|导出为|导出成)(?:一份|一个)?" + kind + "$", "u"),
    ) ?? body.match(new RegExp("^(?:生成|整理|导出|制作)(?:一下)?\\s*(.+?)\\s*的" + kind + "$", "u"))
  if (!parts) {
    if (/^(?:把|将|生成|导出|制作|整理)/.test(body) && /待办(?:事项)?清单|行动项清单|待办表/.test(body))
      return { error: help }
    return null
  }
  const sheet = { sort: false, hideDone: false }
  const name = unwrap(parts[1])
  if (/^(?:刚才|刚刚|上次)?(?:这|那)份(?:纪要|会议纪要|文件|文档)$/.test(name))
    return prior ? { name: prior.name, original: prior.hash, sheet } : { error: help }
  return allowed(name) && (name.match(/\.(?:markdown|md|txt)(?![a-z0-9])/gi) || []).length === 1
    ? { name, sheet }
    : { error: help }
}

const labels = { open: "未完成", done: "已完成", uncertain: "待确认", cancelled: "已取消" }
function field(r) {
  return (r.owner || "待确认") + "  ·  " + (r.sortKey ? r.due : r.due ? r.due + "（待确认）" : "待确认")
}
export const sheetRules = (opts) =>
  (opts.sort ? "按截止日排列，日期未明确的排在末尾" : "按原文顺序") +
  (opts.hideDone ? "，隐藏已完成项" : "，保留已完成项")
function generate(data, name, opts) {
  const rows = meetingRows(data.text)
  if (rows.length > limits.maxRows) throw Error("too large")
  const items = rows.filter((r) => !opts.hideDone || r.status !== "done")
  if (opts.sort)
    items.sort(
      (a, b) => (a.sortKey || "9999-99-99").localeCompare(b.sortKey || "9999-99-99", "en") || a.line - b.line,
    )
  const source = data.text.split(/\r\n|[\r\n\u2028\u2029]/)
  const content = [
    "会议待办清单",
    "来源文件  " + name,
    "原文版本  " + data.hash,
    sheetRules(opts),
    "从原文识别 " + rows.length + " 项，本版列出 " + items.length + " 项。请对照引文核实。",
    "",
  ]
  if (!items.length) content.push("没有符合当前条件的事项。")
  for (const [i, r] of items.entries()) {
    content.push(
      i + 1 + ". [" + labels[r.status] + "]  " + r.task,
      "   负责人  " + field(r).replace("  ·  ", "    截止日  "),
      "   第 " + r.line + " 行原文  " + source[r.line - 1],
      "",
    )
  }
  const text = content.join("\n") + "\n"
  if (Buffer.byteLength(text) > limits.maxFileBytes) throw Error("too large")
  const sheet = {
    v: 1,
    sort: opts.sort,
    hideDone: opts.hideDone,
    count: rows.length,
    shown: items.length,
    pending: items.filter((r) => r.status === "uncertain" || !r.owner || !r.sortKey).length,
    id: rows.length ? digest(text) : "",
  }
  return {
    items,
    text,
    sheet,
    source,
    lines: rows.slice(0, 8).map((r) => r.line),
    last: rows.at(-1)?.line ?? 0,
    count: rows.length,
  }
}
const location = (home, id) => {
  const dir = path.join(home, "work", "outputs")
  const name = "待办-" + id.slice(0, 20) + ".txt"
  return { dir, name, file: path.join(dir, name) }
}
function matches(g, f) {
  return validSheet(f.sheet) && Object.keys(g.sheet).every((k) => g.sheet[k] === f.sheet[k])
}
// Recovered checkpoints and question/display paths never have the power to publish.
export function makeSheet(home, request, load) {
  if (!sheetOptions(request.sheet)) return { error: help }
  let data, initial
  try {
    data = load(home, request.name)
    if (request.original && data.hash !== request.original)
      return { error: "原纪要已经变了。请重新指定文件全名生成新版清单。" }
    initial = generate(data, request.name, request.sheet)
  } catch (e) {
    return {
      error:
        e.message === "too large"
          ? "清单会超出上限，请把纪要分成几份。没有生成不完整的文件。"
          : "请检查共享文件、编码和敏感信息。这次没有生成清单。",
    }
  }
  const check = () => {
    if (load(home, request.name).hash !== data.hash) throw Error("changed")
    return initial
  }
  return {
    find: check,
    // Sorting and hiding completed rows never change the positions granted to DSH.
    edition(f, opts) {
      if (!sheetOptions(opts) || f?.name !== request.name || f.hash !== data.hash || !matches(check(), f))
        throw Error("changed")
      if (opts.sort === initial.sheet.sort && opts.hideDone === initial.sheet.hideDone) return f
      const updated = generate(data, request.name, opts)
      if (updated.count !== initial.count || updated.last !== initial.last ||
          updated.lines.join() !== initial.lines.join()) throw Error("changed")
      initial = updated
      return { ...f, sheet: updated.sheet }
    },
    publish(f) {
      if (f?.kind !== "document" || f.name !== request.name || f.hash !== data.hash || !matches(check(), f))
        throw Error("changed")
      // The old export may have been replaced while DSH checked the rows.
      if (request.basedOn) inspectSheet(home, request.basedOn, load(home, request.name))
      if (initial.sheet.id) {
        const { dir, name } = location(home, initial.sheet.id)
        publishText(dir, name, Buffer.from(initial.text))
      }
    },
  }
}
export function inspectSheet(home, f, data) {
  if (data.hash !== f.hash || !validSheet(f.sheet)) throw Error("changed")
  const g = generate(data, f.name, f.sheet)
  if (!matches(g, f)) throw Error("not verified")
  if (!g.sheet.id) return g
  const { dir, name, file } = location(home, g.sheet.id)
  const output = readDocument(dir, name)
  if (output.hash !== g.sheet.id || output.text !== g.text) throw Error("not verified")
  return { ...g, file }
}
export function sheetSummary(f) {
  const s = f.sheet
  if (!s.count)
    return (
      "「" + f.name + "」里没识别出明确的待办，没有生成文件。可以用勾选框或带事项、负责人、截止日的表格。"
    )
  return (
    "「" +
    f.name +
    "」共识别 " +
    s.count +
    " 项，" +
    sheetRules(s) +
    "。本版 " +
    s.shown +
    " 项，其中 " +
    s.pending +
    " 项待确认。"
  )
}
// A reminder is shown without another request. Only the explicitly
// chosen item's fields belong here. The original row may include notes.
export function sheetItemText(f, g, ordinal, fieldName) {
  const row = g.items[ordinal - 1]
  if (!row) return null
  const who = "负责人 " + (row.owner || "待确认")
  const due = "截止日 " + (row.sortKey ? row.due : row.due ? row.due + "（待确认）" : "待确认")
  const line = "原文第 " + row.line + " 行"
  if (fieldName === "owner") return who + "（" + line + "）。"
  if (fieldName === "due") return due + "（" + line + "）。"
  return "《" + f.name + "》第 " + ordinal + " 条（" + line + "）\n" +
    row.task + " · " + labels[row.status] + "\n" + who + " · " + due
}
export function sheetText(f, g, q = "") {
  if (!f.sheet.count) return sheetSummary(f)
  if (/文件在哪|保存在哪|路径/.test(q)) return "这版文件保存在\n" + g.file
  const match = /第([一二三四五六七八九十两0-9]+)(条|项|行)/.exec(q)
  const short = (v, limit) => (v.length > limit ? Array.from(v).slice(0, limit).join("") + "…" : v)
  const display = (r, i) => {
    const detail = [short(r.owner, 40), r.due, r.status !== "uncertain" ? labels[r.status] : ""].filter(
      Boolean,
    )
    const missing = [!r.owner && "负责人", !r.sortKey && "截止日"].filter(Boolean)
    if (missing.length) detail.push(missing.join("和") + "待确认")
    else if (r.status === "uncertain") detail.push("状态待确认")
    return i + 1 + ". " + short(r.task, 90) + "  ·  " + detail.join("  ·  ") + "（第 " + r.line + " 行）"
  }
  if (match) {
    const n = parseNumber(match[1])
    const i = match[2] === "行" ? g.items.findIndex((r) => r.line === n) : n - 1
    const r = g.items[i]
    if (!r) return "这版清单没有这一条。"
    return display(r, i) + "\n第 " + r.line + " 行原文「" + short(g.source[r.line - 1], 512) + "」"
  }
  return [
    sheetSummary(f),
    ...g.items.slice(0, 3).map(display),
    g.items.length > 3 ? "其余项目见清单文件。" : "",
    "可点「查看清单文件」，也可以问我「清单保存在哪」。",
  ]
    .filter(Boolean)
    .join("\n")
}
export const sheetQuery = (q) =>
  !/^(?:那|这)?呢$/.test(q) &&
  /^(?:那|这|刚才的)?(?:第[一二三四五六七八九十两0-9]+[条项行]的?)?(?:原文|原句|哪一行|行号|谁负责|负责人(?:是谁)?|截止日(?:期)?|什么时候截止|来源|清单文件在哪|清单保存在哪|文件在哪|保存在哪|清单路径|查看待办清单|查看清单|待办清单|待办有哪些|有哪些待办|是什么|呢)(?:呢|呀|啊|来着|里|儿)?$/.test(
    q,
  )
