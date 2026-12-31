// Extractive, line-addressed notes. No generated claims. The section filters
// and coverage ranking are hints for the reader, never instructions to an agent.
const modes = ["overview", "actions", "decisions", "risks"]
const labels = { overview: "重点", actions: "待办", decisions: "决定", risks: "风险" }
const kinds = {
  overview: /^(?:重点|要点|摘要|主要内容|主要信息|核心内容|关键点|关键内容|概要|结论和待办)$/,
  actions: /^(?:待办|待办项|待办事项|未完成事项|行动项|任务清单|后续安排|要做的事|下一步)$/,
  decisions: /^(?:决定|决议|结论|决策|已定事项|决定事项|定下来的事)$/,
  risks: /^(?:风险|风险项|隐患|阻塞项|卡点|风险点|潜在风险|风险和问题)$/,
}
const topic = (s) => modes.find((k) => kinds[k].test(s))
const cap = (k) => (k === "overview" ? 5 : 8)
export const briefLabel = (k) => labels[k]
export const briefMode = (k) => modes.includes(k)
const copies = new WeakMap()
const selected = new WeakMap()

// The file name is separately validated by the same allowlist and loader
// as literal search. Do not expand a search for a quoted keyword.
export function namedBrief(s) {
  const verb =
    /^(?:总结一下|总结|概括一下|概括|提炼一下|提炼|梳理一下|梳理|归纳一下|归纳|整理一下|整理|提取一下|提取|列出|读一下|读读|阅读|速读|看一下|看看|从)/
  const prefix = verb.exec(s)?.[0] ?? ""
  const head = /^(?:总结|概括|提炼|梳理|归纳|整理|提取|列出|读|阅读|速读)/.test(prefix)
  const parts = /^(.+?\.(?:md|markdown|txt)[」』》”"]?)\s*(.*)$/iu.exec(s.slice(prefix.length).trim())
  if (
    !parts ||
    /[\r\n/\\]/.test(s) ||
    s.length > 240 ||
    (s.match(/\.(?:md|markdown|txt)(?![a-z0-9])/gi)?.length ?? 0) !== 1
  )
    return head ? { invalid: true } : null
  const [, file, tail] = parts
  if (!prefix && !/^(?:讲了什么|主要说了什么|说了什么|讲的什么|写了什么|有哪些待办|有哪些风险)$/.test(tail))
    return null
  let mode
  if (!tail && head && !/^(?:提取|列出)/.test(prefix)) mode = "overview"
  if (/^(?:讲了什么|主要说了什么|说了什么|讲的什么|写了什么)$/.test(tail)) mode = "overview"
  if (tail) {
    const category = tail
      .replace(/^(?:里面|里的|中的|内的|里|中|内|的|[，,])\s*/u, "")
      .replace(/^(?:有哪些|有什么|讲讲|说说|提取|列出|总结一下|总结|归纳|整理一下|整理|提炼)\s*/, "")
    if ((prefix || /^(?:有哪些|有什么)/.test(tail)) && category !== tail) mode ??= topic(category)
  }
  if (mode) return { file, mode }
  return head ? { invalid: true } : null
}

const todo =
  /(?:待办|行动项|跟进人|下一步|负责人|需(?:在|将|让|于|尽快)|需要(?:尽快|完成|跟进|确认|处理|联系|安排|提交|补充|更新|核对|提供|采购|交付|复查)|请.{1,16}(?:完成|提交|核对|跟进|提供|确认|给出)|负责(?:人|提交|确认|处理|跟进|完成|检查|对接|整理|核对|更新|落实|准备|交付|寄送|补齐)|由.{1,18}(?:完成|跟进|提交|处理|负责)|(?:周[一二三四五六日]|[0-9一二三四五六七八九十]+[日号点]|明天|今天|明早|今晚|本周|下周|月底|月末|下班|周末)(?:之?前|截止)|\b(?:todo|action items?|to-do)\b)/iu
const done =
  /(?:已(?:经)?(?:全部)?(?:完成|提交|关闭|取消|处理完|办结|解决|交付|发出|落实)|不再需要|不一定需要|无须|不需要|无需|已结项|作废|取消该|(?:没有|暂无|无|不设|没有新的)(?:任何|新的|新增|其他|剩余)?(?:待办|任务|行动项)|(?:待办|行动项)[：: ]*(?:暂无|无|没有)|\b(?:done|closed|cancelled)\b)/iu
const decision =
  /(?:决定|决议|定案|敲定|最终确定|最终采用|确认采用|一致同意|确定为|已批准|已决定|已确定|表决通过|一致通过|决议通过|已通过.{0,14}(?:提案|方案|决议|计划|议案)|结论[：:]|\b(?:decision|agreed|approved)\b)/iu
const undecided =
  /(?:未|不|再|待|再做|没有|还没|暂缓|尚无|无|暂无|还没有)(?:做出|作出|做|作)?(?:最终|任何)?(?:决定|决议|定案|确定|敲定|结论)|(?:待定|待确认|尚在讨论|是否采用|提议|拟定|备选|尚未通过|暂不表决|未拍板|[?？])/u
const risk =
  /(?:风险|阻塞|隐患|卡点|瓶颈|未解决|延期|可能.{0,14}(?:晚|延|不足|影响|导致)|延误|阻碍|卡住|尚缺|缺料|受阻|超期|\b(?:risk|blocked|blocker|delay)\b)/iu
const cleared =
  /(?:暂无|无|没有|不存在|已解除|已排除|已解决|并未)(?:新的|新增|其他|任何|明显)?(?:风险|隐患|阻塞|卡点|延期)|(?:风险|隐患|阻塞|卡点)[：: ]*(?:无|暂无|已(?:经)?(?:解除|解决|排除|消除))|(?:不再|不会)延期/iu
const headingMode = (s) =>
  topic(s) ??
  (/^(?:todos?|to-do|action items?)$/i.test(s)
    ? "actions"
    : /^decisions?$/i.test(s)
      ? "decisions"
      : /^risks?$/i.test(s)
        ? "risks"
        : null)
const deadline =
  /(?:截止|交期|上线|验收|交付|期限|负责|完成|目标|日期|\d{1,2}[:：]\d\d|\d{1,2}[月日号]|周[一二三四五六日天])/u

// Bounded term profiles favour representative lines. Coverage adds different
// sections and types before near duplicates. Restore physical order for quotes.
function terms(s) {
  const words = s.toLowerCase().match(/[a-z0-9]+|[\p{Script=Han}]+/gu) ?? []
  const out = new Set()
  for (const w of words) {
    if (/^[a-z0-9]/.test(w)) out.add(w)
    else for (let i = 1; i < w.length && out.size < 48; i++) out.add(w.slice(i - 1, i + 1))
    if (out.size >= 48) break
  }
  return out
}
function top(rows) {
  const freq = new Map()
  for (const r of rows) for (const w of r.words) freq.set(w, (freq.get(w) ?? 0) + 1)
  const used = new Set(),
    sections = new Set(),
    covered = new Set(),
    seen = new Set()
  for (let i = 0; i < cap("overview"); i++) {
    let choice,
      high = -Infinity
    for (const r of rows) {
      if (used.has(r.n)) continue
      let repeated = 0,
        common = 0
      for (const w of r.words) {
        if (seen.has(w)) repeated++
        if (freq.get(w) > 1) common++
      }
      const len = Math.max(1, r.words.size)
      const score =
        r.score +
        (sections.has(r.section) ? 0 : 2) +
        (r.flags.some((k) => !covered.has(k)) ? 4 : 0) +
        (1.5 * common) / len -
        (5 * repeated) / len
      if (score > high) {
        high = score
        choice = r
      }
    }
    if (!choice) break
    used.add(choice.n)
    sections.add(choice.section)
    for (const k of choice.flags) covered.add(k)
    for (const w of choice.words) seen.add(w)
  }
  return [...used].sort((a, b) => a - b)
}
export function extractBrief(text, mode) {
  if (!briefMode(mode)) throw Error("invalid brief")
  const rows = text.split(/\r\n|[\r\n\u2028\u2029]/)
  const groups = { overview: [], actions: [], decisions: [], risks: [] }
  const candidates = [],
    seen = new Set()
  let section = 0,
    under = null,
    fence = null,
    comment = false
  for (let i = 0; i < rows.length; i++) {
    const line = rows[i].trim()
    const mark = /^([\x60]{3,}|~{3,})/.exec(line)
    if (fence) {
      if (
        mark &&
        mark[1][0] === fence[0] &&
        mark[1].length >= fence.length &&
        !line.slice(mark[0].length).trim()
      )
        fence = null
      continue
    }
    if (comment || line.includes("<!--")) {
      comment = !line.includes("-->")
      continue
    }
    if (mark) {
      fence = mark[1]
      continue
    }
    if (!line || /^>|^[-=_*|: ]+$/.test(line)) continue
    const h = /^#{1,6}\s+(.{1,160})$/.exec(line)
    const t = line.length <= 192 ? (h?.[1] ?? line).replace(/^[*#\s]+|[：:*#\s]+$/g, "") : ""
    const group = t.length < 32 ? headingMode(t) : null
    if (h || group || (line.length <= 32 && /[：:]$/.test(line))) {
      under = group
      section = i + 1
      continue
    }
    const item = line.replace(/^(?:[-+*•]|\d{1,4}[.)、])\s*/u, "")
    const checked = /^\[[xX✓]\]/.test(item)
    if (
      checked ||
      /^(?:暂无|没有|无|无新增|无新增事项|待定|不适用|none|n\/a)[。.!！]?$/iu.test(item) ||
      !/[\p{L}\p{N}]/u.test(item) ||
      seen.has(item)
    )
      continue
    seen.add(item)
    const active = /^\[ \]/.test(item)
    const flags = []
    if ((active || under === "actions" || todo.test(item)) && !done.test(item)) flags.push("actions")
    if ((under === "decisions" || decision.test(item)) && !undecided.test(item)) flags.push("decisions")
    if ((under === "risks" || risk.test(item)) && !cleared.test(item)) flags.push("risks")
    for (const k of flags) groups[k].push(i + 1)
    // Avoid spending a large term table on punctuation or short fragments.
    if (!flags.length && item.length < 4) continue
    const score =
      (flags.length ? 4 : 0) +
      (active ? 1 : 0) +
      (deadline.test(item) ? 1 : 0) +
      (item !== line ? 0.5 : 0) +
      (item.length >= 8 && item.length <= 140 ? 1 : 0)
    candidates.push({ n: i + 1, section, score, flags, words: terms(item.slice(0, 256)) })
  }
  groups.overview = top(candidates)
  const all = positions(groups)
  // Only the first page's locators and counts are durable. Other pages are
  // views of the same verified bytes, not separate reads by the worker.
  const brief = { mode, totals: {} }
  for (const k of modes) {
    brief[k] = groups[k].slice(0, cap(k))
    brief.totals[k] = groups[k].length
  }
  return { rows, groups, brief, lines: all.slice(0, 8), count: all.length, last: all.at(-1) ?? 0 }
}
function positions(b) {
  return [...new Set(modes.flatMap((k) => b[k]))].sort((a, b) => a - b)
}
export function validBrief(b) {
  return (
    !!b &&
    typeof b === "object" &&
    !Array.isArray(b) &&
    Object.keys(b).length === 6 &&
    Object.hasOwn(b, "mode") &&
    Object.hasOwn(b, "totals") &&
    !!b.totals &&
    typeof b.totals === "object" &&
    !Array.isArray(b.totals) &&
    Object.keys(b.totals).length === 4 &&
    briefMode(b.mode) &&
    modes.every(
      (k) =>
        Object.hasOwn(b, k) &&
        Array.isArray(b[k]) &&
        Object.hasOwn(b.totals, k) &&
        Number.isSafeInteger(b.totals[k]) &&
        !Object.is(b.totals[k], -0) &&
        b.totals[k] >= 0 &&
        b.totals[k] <= (k === "overview" ? cap(k) : 262144) &&
        b[k].length === Math.min(b.totals[k], cap(k)) &&
        b[k].every((n, i) => Number.isSafeInteger(n) && n > (b[k][i - 1] ?? 0) && n <= 262144),
    )
  )
}
// Center the excerpt on the relevant phrase, even when the entire document
// is one physical line. Mark both cuts and never splice separate passages.
const anchors = { actions: todo, decisions: decision, risks: risk }
function excerpt(raw, mode) {
  const s = raw.trim()
  const chars = Array.from(s)
  if (chars.length <= 156) return s
  const hits = (anchors[mode] ? [anchors[mode]] : [decision, todo, risk, deadline])
    .map((r) => s.search(r))
    .filter((i) => i >= 0)
  const pos = hits.length ? Math.min(...hits) : 0
  const center = Array.from(s.slice(0, pos)).length
  let start = Math.min(Math.max(0, center - 56), chars.length - 156)
  for (let i = center - 1; i >= start; i--)
    if (/[。！？!?；;]/.test(chars[i])) {
      start = i + 1
      break
    }
  const end = Math.min(chars.length, start + 156)
  return (start ? "…" : "") + chars.slice(start, end).join("") + (end < chars.length ? "…" : "")
}
export function bindBrief(f, scan) {
  if (
    !validBrief(f.brief) ||
    scan.brief.mode !== f.brief.mode ||
    modes.some(
      (k) =>
        scan.brief.totals[k] !== f.brief.totals[k] ||
        JSON.stringify(scan.brief[k]) !== JSON.stringify(f.brief[k]),
    )
  )
    return false
  const rows = new Map(positions(scan.groups).map((n) => [n, scan.rows[n - 1]]))
  copies.set(f, { groups: scan.groups, rows })
  return true
}
export function briefSummary(f, mode = f.brief.mode) {
  const lines = f.brief[mode],
    name = "「" + f.name + "」"
  if (!lines.length) return name + "中没筛到明显的" + labels[mode] + "。"
  const total = f.brief.totals[mode]
  const prefix = total > lines.length ? "（共 " + total + " 条，首页）" : ""
  return name + "的" + labels[mode] + "摘录" + prefix + "来自第 " + lines.join("、") + " 行。"
}
function num(x) {
  if (/^\d+$/.test(x)) return Number(x)
  const digits = "零一二三四五六七八九"
  const value = x.replace("两", "二")
  if (value.length === 1 && value !== "十") return digits.indexOf(value)
  const m = /^([一二三四五六七八九]?)十([一二三四五六七八九]?)$/.exec(value)
  return m ? (m[1] ? digits.indexOf(m[1]) : 1) * 10 + (m[2] ? digits.indexOf(m[2]) : 0) : -1
}
function request(q) {
  if (/^(?:看|看一下|再看)?(?:下一页|下页|继续看下一页)(?:呢|吧)?$/.test(q)) return { step: 1 }
  if (/^(?:回到|看)?(?:上一页|上页)(?:呢|吧)?$/.test(q)) return { step: -1 }
  const s = q
    .replace(/^(?:那|再|还有|这份文档的|这份文件的|刚才的|里面的)?(?:有哪些|有什么|看看|说说|讲讲|列出)?/, "")
    .replace(/(?:呢|呀|啊|吗|来着|有哪些|是什么|说说看)$/, "")
  const mode = topic(s)
  if (mode) return { mode }
  const one =
    /^第([一二三四五六七八九十两0-9]+)[条项处](?:的)?(?:原文|原句|内容|出处|来源|在哪|在哪里|在哪儿|在哪一行|在哪写的|是在哪写的|是哪儿写的|是哪里写的|写了什么|怎么写的|是什么)?$/.exec(
      s,
    )
  if (one) return { which: num(one[1]) }
  if (/^(?:这条|那条|这一条|这句|这)是?(?:哪儿写的|哪里写的|在哪写的|在哪一行|出自哪里|从哪来的)$/.test(s))
    return { single: true }
  return null
}
export function briefIntent(q) {
  return request(q) !== null
}
// Only commit the section/page after an actual, authorized response.
// Recognition, polling and retries must never advance an unseen page.
export function noteBrief(f, q) {
  if (!f?.brief) return
  const asked = request(q.replace(/[。？?！!，,~～\s]/gu, ""))
  if (asked?.mode) selected.set(f, { mode: asked.mode, page: 0 })
  else if (asked?.step && copies.has(f)) {
    const { mode, page } = selected.get(f) ?? { mode: f.brief.mode, page: 0 }
    const next = page + asked.step
    if (next >= 0 && next * cap(mode) < f.brief.totals[mode]) selected.set(f, { mode, page: next })
  } else if (!asked && !/原文|摘录|哪几行|行号/.test(q)) selected.delete(f)
}
export function renderBrief(f, q = "") {
  const b = f.brief
  const ask = request(q)
  const prior = selected.get(f)
  const mode = q ? (ask?.mode ?? prior?.mode ?? b.mode) : b.mode
  const page = q && !ask?.mode ? (prior?.page ?? 0) + (ask?.step ?? 0) : 0
  const lines = copies.get(f)?.groups[mode] ?? b[mode],
    label = labels[mode]
  if (q && !ask && !/^(?:的)?(?:原文|摘录|原句|有哪些原文|给我看看原文)(?:呢|啊|呀)?$/.test(q)) {
    if (/^(?:第[0-9]+行)(?:原文|的原文|怎么写的|写了什么|是什么)(?:呢)?$/.test(q)) {
      const n = Number(q.match(/[0-9]+/)[0])
      const i = lines.indexOf(n)
      if (i < 0) return "第 " + n + " 行不在这组摘录里。"
      return describe(f, mode, i + 1)
    }
    if (/^(?:哪几行|在哪几行|在哪一行|行号|来源|哪份文档|哪份文件|一共几行|多少行|几行)(?:呢|啊|呀)?$/.test(q))
      return briefSummary(f, mode)
    return null
  }
  if (!lines.length) return briefSummary(f, mode)
  if (ask?.single && lines.length !== 1) return "想看哪一条" + label + "的出处？可以说「第二条原文呢」。"
  const index = ask?.single ? 1 : ask?.which
  return describe(f, mode, index, page)
}
function describe(f, k, index, page = 0) {
  const label = labels[k],
    total = f.brief.totals[k]
  if (index !== undefined && (index < 1 || index > total)) return "这组" + label + "摘录只有 " + total + " 条。"
  const data = copies.get(f)
  if (!data) return briefSummary(f, k) + "只保留了位置。要看原文，请再说「重新读一下刚才那份文档」。"
  const lines = data.groups[k]
  const quote = (n) => excerpt(data.rows.get(n), k)
  if (index !== undefined) {
    const n = lines[index - 1]
    return "「" + f.name + "」第 " + n + " 行原文「" + quote(n) + "」"
  }
  const limit = cap(k),
    offset = page * limit
  if (offset < 0) return "这已经是" + label + "摘录的第一页了。"
  if (offset >= total) return "这已经是" + label + "摘录的最后一页了。"
  const info =
    total > limit
      ? "（共 " +
        total +
        " 条，每页最多 " +
        limit +
        " 条" +
        (offset + limit < total ? "，可以问「下一页」" : "") +
        "）"
      : ""
  return (
    "「" +
    f.name +
    "」的" +
    label +
    "摘录" +
    info +
    "\n" +
    lines
      .slice(offset, offset + limit)
      .map((n, i) => offset + i + 1 + ". 第 " + n + " 行「" + quote(n) + "」")
      .join("\n")
  )
}
