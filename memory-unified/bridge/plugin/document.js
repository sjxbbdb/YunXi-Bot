// Literal line search and extractive briefs for one named file. Only the owner sees
// text: the DSH tool returns line positions and the checkpoint stores a locator.
import path from "node:path"
import {
  makeSheet,
  sheetOptions,
  reviseSheet,
  sheetRequest,
  sheetSummary,
  sheetQuery,
  sheetText,
  sheetItemText,
  validSheet,
  inspectSheet,
} from "./checklist.js"
import {
  bindBrief,
  briefIntent,
  briefLabel,
  briefMode,
  briefSummary,
  extractBrief,
  namedBrief,
  renderBrief,
  validBrief,
} from "./document-brief.js"
import { inspectLetter, letterText, mailIntent } from "./mail.js"
import { mailTitle, readMail, publishMail, documentTitle, readDocument, publishText, limits } from "./work-source.js"

const maxShown = 8
const evidence = new WeakMap()
const help = "请说出工作收件夹里的文件全名和关键词，例如「在周会纪要.md里找『验收』」。这次没有读取。"
const badMail = "邮件无法安全核对。请选有发件人、主题和单一纯文本正文的 UTF-8 或 ASCII 邮件，大小不超过 256 KiB。"
const cannotRead = "没能安全读取这份文档。请确认文件全名、UTF-8 编码和共享位置，大小不超过 256 KiB。"
const sensitive = "这份资料可能包含凭证或私人设定，我没有把它交给后台。请使用去掉敏感内容的工作副本。"
const unsafe =
  /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/u
const secrets =
  /(?:api[ _-]?key|access[ _-]?(?:token|key)|secret(?:[ _-]?key)?|password|passwd|私钥|密钥|登录密码|账号密码|访问令牌|口令|验证码|密码|authorization|credentials?|bearer|token)\s*["']?\s*(?:[:=：]|为|是|\s+\S)|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:sk[-_]|gh[pousr]_)[A-Za-z0-9_-]{12,}|\bAKIA[A-Z0-9]{16}\b|\beyJ[\w-]{9,}\.[\w-]+\.|:\/\/[^\s/]+:[^\s/]+@|SOUL_ORIGINAL_(?:BEGIN|END)/iu
const privateName =
  /^(?:soul|persona|profile|identity|agents|credentials?|secrets?|passwords?|灵魂|人格|用户画像)[. _-]|凭证|私钥|密码|密钥|令牌|token|api[-_ ]?key/iu
const allowedName = (n) =>
  typeof n === "string" &&
  documentTitle.test(n) && shareableName(n)
export const shareableName = n =>
  !privateName.test(n) &&
  !secrets.test(n) &&
  !/\d{11}|[a-zA-Z0-9_-]{28}/.test(n)
const allowedMail = name => typeof name === "string" && mailTitle.test(name) && shareableName(name)
const safeKey = (k) =>
  k.length >= 1 &&
  k.length <= 64 &&
  /^[\p{L}\p{N}\p{M}_ .+#%（）()·-]+$/u.test(k) &&
  /[\p{L}\p{N}]/u.test(k) &&
  !secrets.test(k) &&
  !privateName.test(k) &&
  !/\d{11}|[a-zA-Z0-9_-]{28}/.test(k)
const spoken = /^(?:云熙[，, ]*)?(?:请|麻烦)?你?(?:帮我|给我|帮忙|替我)?/
const command =
  /^(?:查一查|查一下|查找|查看|查询|查查|查|搜索|搜一下|搜搜|搜|寻找|找一下|找找|找|看看|看一下|检索)/
const reference = /\.(?:md|markdown|txt)(?![a-z0-9])/i
const repeat =
  /^(?:刚才|刚刚|还是|同一|上次)(?:那|这)?份(?:文件|文档|笔记)[，, ]*(?:改查|改搜|改找|换成|再查|再找|再搜)(?:一下)?/
function unwrap(s) {
  const pairs = { "「": "」", "『": "』", "《": "》", "“": "”", '"': '"' }
  return pairs[s[0]] && s.endsWith(pairs[s[0]]) ? s.slice(1, -1) : s
}
function phrase(raw) {
  const s = raw
    .trim()
    .replace(/(?:的原文|的原句|的行号|在哪一行|出现在哪几行|在哪几行|写在哪|在哪儿|在哪里|相关的原文)$/, "")
    .trim()
  const v = unwrap(s)
  // Require quotation for multi-word requests, so a trailing instruction
  // or a second filename cannot become part of a search by accident.
  if (
    v === s &&
    (/[\s，,。！；;]|(?:然后|顺便|并且|别查|不用查|不要查|发给|发送|删除|打开|改写)/.test(v) ||
      reference.test(v))
  )
    return null
  return safeKey(v) ? v : null
}
export function documentRequest(text, focus, explicit = false) {
  const body = text
    .trim()
    .replace(spoken, "")
    .trim()
    .replace(/[。！!？?]+$/u, "")
    .trim()
  if (
    /^(?:重读|重看|重新读|重新看|再读|再看|重新总结)(?:一下|一遍)?(?:刚才|上次|刚刚)?(?:这|那)份(?:文档|文件|笔记)(?:的重点|的摘要)?$/.test(
      body,
    )
  ) {
    const f = focus?.fact
    if (!f?.brief || f.kind !== "document" || !validDocument(f))
      return { error: "没确定是哪一份摘要。请说「总结」和文档全名。" }
    return { name: f.name, mode: f.brief.mode, original: f.hash }
  }
  if (/\.eml\b/i.test(body)) {
    const m = /^(?:分析|查看|看看|读一下|读一读|核对|检查|处理)(?:一下)?(?:这封邮件)?\s*(.+?\.eml[」》”"]?)(?:[，, ]*(?:并|再)?(?:拟(?:一份|个)?回复草稿|起草回信|看看要不要回复|需要回复吗|什么时候截止|的截止时间))?$/iu.exec(body)
    const name = m && unwrap(m[1])
    return name && allowedMail(name) ? { name, mail:true } :
      { error:"请点「选文件」选择一封邮件，或说「分析《文件名.eml》并拟回复草稿」。不会发送邮件。" }
  }
  const prior = focus?.fact
  if (!/[？?]$/.test(text.trim())) {
    const sheet = sheetRequest(
      body,
      prior?.kind === "document" && validDocument(prior) ? prior : null,
      unwrap,
      allowedName,
    )
    if (sheet) return sheet
  }
  const again = repeat.exec(body)
  if (again) {
    const key = phrase(body.slice(again[0].length))
    const f = focus?.fact
    if (!key || f?.kind !== "document" || !evidence.has(f)) return { error: help }
    return { name: f.name, key, original: f.hash }
  }
  if (!reference.test(body)) return null
  const brief = namedBrief(body)
  if (brief) {
    if (brief.invalid) return { error: "请一次只指定一份共享文档，例如「总结周会纪要.md」。" }
    const name = unwrap(brief.file)
    return allowedName(name)
      ? { name, mode: brief.mode }
      : { error: privateName.test(name) ? sensitive : help }
  }
  if (!command.test(body) && !/^(?:在|从|到)/.test(body)) return explicit ? { error: help } : null
  if (
    body.length > 240 ||
    /[\r\n/\\]|(?:不要|别|不用|无需)(?:再)?(?:查|看|找|读)|(?:之前|上次|昨天)(?:查|看|找)(?:到|过)?的/.test(
      body,
    ) ||
    (body.match(/\.(?:md|markdown|txt)(?![a-z0-9])/gi) || []).length !== 1
  )
    return { error: help }
  const initial = command.exec(body)
  const s = body.slice(initial?.[0].length ?? 1).trim()
  const m = /^(.+?\.(?:markdown|md|txt)[」』》”"]?)\s*(.*)$/iu.exec(s)
  if (!m) return { error: help }
  const name = unwrap(m[1])
  if (!allowedName(name)) return { error: privateName.test(name) ? sensitive : help }
  if (!/^(?:里面|里|中|内|的)/.test(m[2]) && !command.test(m[2]) && !/^[「『《“"]/.test(m[2]))
    return { error: help }
  const rest = m[2].replace(/^(?:里面|里|中|内)(?:的)?|^的/, "").trim()
  const verb = command.exec(rest)
  if (!initial && !verb) return { error: help }
  if (/^(?:找到|查到|看到|搜到)/.test(rest)) return { error: help }
  const arg = rest
    .slice(verb?.[0].length ?? 0)
    .trim()
    .replace(/^(?:关于|关键词|包含|有关)\s*/, "")
  const key = phrase(arg)
  if (!key) return { error: help }
  return { name, key }
}
// Choosing a file only stages it in the panel. The explicit Send action binds
// one named, bounded UTF-8 copy to one local command. No arbitrary path input.
export function shareDocument(home, doc, attachment) {
  if (
    (!doc?.sheet && !doc?.mail) ||
    doc.original ||
    !(doc.mail ? allowedMail(doc.name) : allowedName(doc.name)) ||
    !attachment ||
    Object.keys(attachment).length !== 2 ||
    doc.name !== attachment.name ||
    typeof attachment.base64 !== "string" ||
    attachment.base64.length > 4 * Math.ceil(limits.maxFileBytes / 3)
  )
    return { error: help }
  const decoded = decodeShare(attachment)
  if (decoded.error) return decoded
  try {
    if (doc.mail) checkedMail(decoded.text)
    const publish = doc.mail ? publishMail : publishText
    return { ...doc, original: publish(path.join(home, "work", "inbox"), doc.name, decoded.bytes) }
  } catch (e) {
    if (e.message === "sensitive") return {error:sensitive}
    if (e.message === "mail") return {error:badMail}
    return { error: "没能核实工作副本。请检查 UTF-8 编码和文件名，同名文件内容不同时请先换名。没有覆盖已有文件。" }
  }
}

export function decodeShare(attachment) {
  try {
    const bytes = Buffer.from(attachment.base64, "base64")
    if (!bytes.length || bytes.toString("base64") !== attachment.base64 || bytes.length > limits.maxFileBytes)
      return { error: cannotRead }
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes)
    if (!text.trim() || unsafe.test(text)) return { error: cannotRead }
    if (secrets.test(text)) return { error: sensitive }
    return { bytes, text }
  } catch {
    return {
      error: "没能核实工作副本。请检查 UTF-8 编码和文件名，同名文件内容不同时请先换名。没有覆盖已有文件。",
    }
  }
}
function checkedMail(text) {
  try {
    if (unsafe.test(text) || secrets.test(text)) throw Error("sensitive")
    return inspectLetter(text, secrets)
  } catch (e) {
    throw Error(e.message === "sensitive" ? "sensitive" : "mail")
  }
}
function loadLetter(home, name) {
  if (!allowedMail(name)) throw Error("denied")
  const data = readMail(path.join(home, "work", "inbox"), name)
  return { hash:data.hash, hits:checkedMail(data.text) }
}

function load(home, name) {
  if (!allowedName(name)) throw Error("denied")
  const data = readDocument(path.join(home, "work", "inbox"), name)
  if (unsafe.test(data.text)) throw Error("invalid")
  if (secrets.test(data.text)) throw Error("sensitive")
  return data
}
// Exact case and physical lines. Count a line once, even if the keyword repeats.
function locate(text, key) {
  const rows = text.split(/\r\n|[\r\n\u2028\u2029]/)
  const lines = []
  let count = 0,
    last = 0
  for (let i = 0; i < rows.length; i++) {
    if (!rows[i].includes(key)) continue
    count++
    last = i + 1
    if (lines.length < maxShown) lines.push(last)
  }
  return { rows, lines, count, last }
}
function snippet(s, key) {
  const chars = Array.from(s)
  if (chars.length <= 128) return s
  const offset = Array.from(s.slice(0, s.indexOf(key))).length
  const start = Math.max(0, Math.min(offset - 32, chars.length - 128))
  return (
    (start ? "…" : "") + chars.slice(start, start + 128).join("") + (start + 128 < chars.length ? "…" : "")
  )
}
// The worker contract allows one unambiguous object. JSON.parse alone
// would silently discard a conflicting value for a duplicate key.
export function documentResult(text, structured) {
  if (!text) return structured
  if (structured != null || text.length > 512) return null
  const block = /^\x60{3}(?:json)?\s*(\{[^{}\x60]*\})\s*\x60{3}$/i.exec(text)
  const raw = block?.[1] ?? text
  if (!/^\{\s*"(?:count|first|last)"\s*:\s*\d+(?:\s*,\s*"(?:count|first|last)"\s*:\s*\d+){2}\s*\}$/.test(raw))
    return null
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}
export function validSheetPlan(p) {
  return !!p && Object.keys(p).length === 3 && allowedName(p.name) && sheetOptions(p.sheet) &&
    typeof p.original === "string" && /^[0-9a-f]{64}$/.test(p.original)
}

export function sheetEdit(text, plan) {
  const body = text.trim().replace(spoken, "").trim().replace(/[。！!]+$/u, "").trim()
  return reviseSheet(body, plan?.sheet)
}

export function makeDocument(home, request) {
  const { name, key, original, mode, mail } = request
  const brief = Object.hasOwn(request, "mode")
  const exporting = Object.hasOwn(request, "sheet")
  if (exporting && (brief || Object.hasOwn(request, "key"))) return { error: help }
  if (
    (mail ? mail !== true || !allowedMail(name) || brief || exporting || Object.hasOwn(request, "key") : !allowedName(name)) ||
    (!exporting && !mail &&
      (brief ? !briefMode(mode) || Object.hasOwn(request, "key") : typeof key !== "string" || !safeKey(key)))
  )
    return { error: help }
  let initial
  try {
    initial = (mail ? loadLetter : load)(home, name).hash
  } catch (e) {
    return { error: e.message === "sensitive" ? sensitive : mail ? badMail : cannotRead }
  }
  if (original && original !== initial)
    return {
      error: mail ? "原邮件已变化，请重新选取核对。" : exporting
        ? "原纪要已经变了。请重新指定文件全名生成新版清单。"
        : brief
          ? "刚才那份文档已经变了。要读新版，请重新说「总结」和文档全名。"
          : "刚才那份文档已经变了。请重新指定文件全名和关键词。",
    }
  const sheet = exporting ? makeSheet(home, { ...request, original: initial }, load) : null
  if (sheet?.error) return sheet
  const find =
    sheet?.find ??
    (() => {
      if (mail) {
        const data = loadLetter(home, name)
        if (data.hash !== initial) throw Error("source changed")
        return data.hits
      }
      const { hash, text } = load(home, name)
      if (hash !== initial) throw Error("source changed")
      return brief ? extractBrief(text, mode) : locate(text, key)
    })
  let used = false
  return {
    kind: "document",
    ...(sheet ? {
      publish: sheet.publish, edition: sheet.edition,
      sheetPlan: { name, original: initial, sheet: request.sheet },
    } : {}),
    label: name + " · " + (mail ? "来信与草稿" : sheet ? "待办清单" : brief ? briefLabel(mode) + "摘录" : "查原文"),
    prompt:
      "只做一次授权文档行号核对。必须调用 yunxi_read_record。工具返回 positions（按升序排列的命中行号）和 omitted（中间省去的行数）。仅返回单行 JSON，恰好三个整数键 count、first、last。count 等于 positions 中数字的个数加 omitted；first 和 last 取数组首尾值。空数组三个值均为 0。不返回其他内容。",
    read() {
      const { lines, last, count } = find()
      const positions = count > lines.length ? [...lines, last] : lines
      used = true
      return { positions, omitted: count - positions.length }
    },
    check(value) {
      if (
        !used ||
        !value ||
        typeof value !== "object" ||
        Array.isArray(value) ||
        Object.keys(value).length !== 3 ||
        !["count", "first", "last"].every(
          (k) => Object.hasOwn(value, k) && Number.isSafeInteger(value[k]) && !Object.is(value[k], -0),
        )
      )
        return null
      let hits
      try {
        hits = find()
      } catch {
        return null
      }
      const { rows, lines, count, last } = hits
      if (value.count !== count || value.first !== (lines[0] ?? 0) || value.last !== last) return null
      if (mail) {
        const f = { kind:"document", name, hash:initial, mail:true }
        bindDocument(home, f)
        return f
      }
      if (sheet) return { kind: "document", name, hash: initial, sheet: hits.sheet }
      if (brief) {
        const f = { kind: "document", name, hash: initial, brief: hits.brief }
        return bindBrief(f, hits) ? f : null
      }
      const fact = { kind: "document", name, hash: initial, lines, count, last }
      evidence.set(
        fact,
        lines.map((i) => snippet(rows[i - 1], key)),
      )
      return fact
    },
  }
}
export function validDocument(f) {
  if (f?.kind === "document" && Object.hasOwn(f, "mail"))
    return f.mail === true && Object.keys(f).sort().join() === "hash,kind,mail,name" &&
      allowedMail(f.name) && typeof f.hash === "string" && /^[a-f0-9]{64}$/.test(f.hash)
  if (f?.kind === "document" && Object.hasOwn(f, "sheet")) {
    return (
      Object.keys(f).length === 4 &&
      ["kind", "name", "hash", "sheet"].every((k) => Object.hasOwn(f, k)) &&
      allowedName(f.name) &&
      typeof f.hash === "string" &&
      /^[a-f0-9]{64}$/.test(f.hash) &&
      validSheet(f.sheet)
    )
  }
  if (f?.kind === "document" && Object.hasOwn(f, "brief"))
    return (
      Object.keys(f).length === 4 &&
      ["kind", "name", "hash", "brief"].every((k) => Object.hasOwn(f, k)) &&
      allowedName(f.name) &&
      typeof f.hash === "string" &&
      /^[a-f0-9]{64}$/.test(f.hash) &&
      validBrief(f.brief)
    )
  return (
    f?.kind === "document" &&
    Object.keys(f).length === 6 &&
    ["kind", "name", "hash", "lines", "count", "last"].every((k) => Object.hasOwn(f, k)) &&
    allowedName(f.name) &&
    typeof f.hash === "string" &&
    /^[a-f0-9]{64}$/.test(f.hash) &&
    [f.count, f.last].every((n) => Number.isSafeInteger(n) && !Object.is(n, -0) && n >= 0 && n <= 262144) &&
    Array.isArray(f.lines) &&
    f.lines.length === Math.min(f.count, maxShown) &&
    f.lines.every((n, i) => Number.isSafeInteger(n) && n > (f.lines[i - 1] ?? 0) && n <= f.last) &&
    (f.count > maxShown ? f.last >= f.lines.at(-1) + f.count - maxShown : f.last === (f.lines.at(-1) ?? 0))
  )
}
// The owning lane attaches the local directory, never the model or a restored path.
const directories = new WeakMap()
export function bindDocument(home, f) {
  if (f?.kind === "document" && (f.sheet || f.mail)) directories.set(f, home)
}
export function verifiedMailView(f, intent, slot) {
  try {
    const home = directories.get(f)
    if (!home || !f.mail || !validDocument(f)) throw Error()
    const {hash,hits} = loadLetter(home,f.name)
    if (hash !== f.hash) throw Error()
    const drafted = hits.status === "request" && ["draft", "short", "formal"].includes(intent)
    return { text: letterText(hits, f.name, intent, slot), drafted }
  } catch {
    return null
  }
}
export function mailView(f, intent, slot) {
  return verifiedMailView(f, intent, slot)?.text ?? "邮件工作副本已变化或不可用。请重新选取原邮件核对，没有发送。"
}
function checkedSheet(f, render) {
  try {
    const home = directories.get(f)
    if (!home || !validDocument(f) || !f.sheet) throw Error()
    return render(inspectSheet(home, f, load(home, f.name)))
  } catch {
    return null
  }
}
export function verifiedSheetView(f, q, full = false) {
  return checkedSheet(f, g => full ? { file: g.file, text: g.text } : sheetText(f, g, q))
}
export function itemView(r, field) {
  return checkedSheet(r.fact, g => sheetItemText(r.fact, g, r.sheetItem, field))
}
export function itemField(q) {
  const ask = q.replace(/^(?:那|这)?(?:一?条|一?项)?(?:待办|事项|任务)?(?:的)?/, "").replace(/(?:呢|来着|啊)$/,"")
  if (/^(?:谁负责|谁来负责|负责人(?:是谁)?|找谁跟进|由谁负责)$/.test(ask)) return "owner"
  if (/^(?:截止日(?:期)?|截止时间|何时截止|什么时候截止|哪天截止|几号截止|什么时候到期|什么时候交)$/.test(ask)) return "due"
  if (/^(?:刚才提醒我(?:跟进)?的是什么|提醒我跟进的是什么|刚才提醒的是哪一项|要跟进什么)$/.test(q)) return "item"
  return null
}
export function sheetView(f, q, full = false) {
  return verifiedSheetView(f, q, full) ?? (full ? null : "原纪要或清单文件已变化或不可用。请重新指定文件核对。")
}
export function currentDocument(home, f) {
  try {
    if (!validDocument(f)) return false
    if (f.mail) {
      if (loadLetter(home,f.name).hash !== f.hash) return false
      bindDocument(home,f)
      return true
    }
    const data = load(home, f.name)
    if (data.hash !== f.hash) return false
    if (f.sheet) {
      inspectSheet(home, f, data)
      bindDocument(home, f)
      return true
    }
    // An unfinished delivery survives restart without persisting excerpts.
    // Recompute all locators from the same bytes before recovering quoted text.
    return !f.brief || bindBrief(f, extractBrief(data.text, f.brief.mode))
  } catch {
    return false
  }
}
export function documentSummary(f) {
  if (f.mail) return "《" + f.name + "》已核对，未发送。可以问「截止时间呢」或「看看原邮件」。"
  if (f.sheet) return sheetSummary(f)
  if (f.brief) return briefSummary(f)
  const source = "「" + f.name + "」"
  if (!f.count) return source + "里没找到完全匹配的行。"
  const extra = f.count > maxShown ? "。这里只列前 " + maxShown + " 行，最后一处在第 " + f.last + " 行" : ""
  return source + "有 " + f.count + " 行匹配，在第 " + f.lines.join("、") + " 行" + extra + "。"
}
function quotes(f, which) {
  const texts = evidence.get(f)
  if (!f.count) return documentSummary(f)
  if (!texts) return "只保留了当时的文件名和行号。要看原文，请告诉我文件名和关键词重新查。"
  if (which !== undefined) {
    if (which >= f.count) return "当时只查到 " + f.count + " 行。"
    if (which >= texts.length) return "只保留了前 " + maxShown + " 条摘录。换个更具体的关键词再查吧。"
    return "第 " + f.lines[which] + " 行原文「" + texts[which] + "」"
  }
  return (
    texts
      .slice(0, 3)
      .map((s, i) => "第 " + f.lines[i] + " 行原文「" + s + "」")
      .join("\n") + (texts.length > 3 ? "\n可以接着问「第四条原文呢」。" : "")
  )
}
export function documentDelivery(r) {
  const f = r?.fact
  if (f?.kind === "document" && f.mail) return mailView(f)
  if (f?.kind === "document" && f.sheet && r.sheetItem)
    return itemView(r) ?? "原纪要或清单已变化，没法核实这条待办。"
  if (f?.kind === "document" && f.sheet) return sheetView(f)
  if (f?.kind === "document" && f.brief) return renderBrief(f)
  if (f?.kind !== "document" || !f.count || !evidence.has(f)) return r?.reply
  return r.reply + "\n" + quotes(f)
}
export function documentQuestion(q, f) {
  if (f?.mail) {
    const intent = mailIntent(q)
    return intent ? mailView(f, intent) : null
  }
  if (f?.sheet) return q && sheetQuery(q) ? sheetView(f, q) : null
  if (f?.brief) return q ? renderBrief(f, q) : null
  if (!f && briefIntent(q)) return "还没有可核实的文档摘录。"
  const line =
    /^(?:那|这|当时|刚才)?第([1-9][0-9]{0,5})行(?:的)?(?:原文|原句|摘录|怎么写的|写了什么|写的什么|写了啥|是什么)(?:呢|呀|啊|来着)?$/.exec(
      q,
    )
  if (line) {
    if (!f) return "还没有已核实的行号。"
    const i = f.lines.indexOf(Number(line[1]))
    if (i < 0) return "这行不在当时保留的摘录里。请指定文件和关键词再查。"
    return quotes(f, i)
  }
  q = q.replace(/^((?:那|这)?第[一二三四五六七八九十0-9两]+[条处])(?:呢|呀|呢呀)$/, "$1原文")

  const m =
    /^(?:那|这|刚才|当时|它)?(?:份文档|份文件|个文件|个文档)?(?:的)?(?:在|有|是|一共|共)?(第?[一二三四五六七八九十0-9两]+[条处项个]的?)?(原文|原句|摘录|哪几行|第几行|哪一行|行号|命中几行|几行|多少行|几处|多少处|哪份文档|哪份文件|来源|在哪几行|在哪一行|在哪个文件里)(?:是|有)?(?:什么|多少)?(?:呢|呀|来着|啊|吗)?$/.exec(
      q,
    )
  if (!m) return null
  if (!f) return "这份文档还没有可核实的结果。"
  if (/原文|原句|摘录/.test(m[2])) {
    if (!m[1]) return quotes(f)
    const token = m[1].replace(/^第|[条处项个]的?$/g, "")
    const n = /^\d+$/.test(token)
      ? Number(token)
      : "零一二三四五六七八九十".indexOf(token.replace("两", "二"))
    if (!Number.isSafeInteger(n) || n < 1) return "请说清要看第几条原文。"
    return quotes(f, n - 1)
  }
  return documentSummary(f)
}
