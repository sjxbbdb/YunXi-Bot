import { chosenInterval, recheckInterval } from "./availability.js"
import { documentQuestion } from "./document.js"
import { sheetQuery } from "./checklist.js"
// A request for an old receipt must never become a new read. Resolve only
// against the bound parent's delivered records, in dispatch order.
import { followup, parseNumber, summary } from "./receipts.js"
import { mailIntent } from "./mail.js"
import { title, documentTitle, mailTitle } from "./work-source.js"
import { localDate, wallTime } from "./local-time.js"

const states = {
  failed: "那次查询失败了，没有拿到完整结果。",
  cancelled: "那次任务已确认停止。",
  unknown: "那次工作的状态还没能确认。",
  unverified: "那次结果没核实，我不能当作事实告诉你。",
  partial: "那次只收到部分结果，还不完整。",
}
const missing = "保留的工作记录里没找到这一项。可以问我「最近查了哪些」。"
const withheld = "还有工作结果暂缓汇报。可以说「现在可以说结果了」。"
const askWhich = "要看哪一次？可以说「倒数第二次查询的结果」。"
const notCurrent =
  "记录只能说明当时的情况。要确认现在的结果，请明确告诉我重新查哪份清单的哪一项，或哪天的日程。"
const clock = (at) => {
  const d = new Date(at)
  return localDate(d) + " " + wallTime(d)
}
function label(r) {
  const f = r.fact
  if (!f) return states[r.status] ?? "还没有可回看的结果。"
  if (f.kind === "table") return "《" + f.name + "》" + f.column + "统计 · " + f.count + " 项"
  if (f.kind === "document" && (f.brief || f.sheet || f.mail)) return summary(f)
  if (f.kind === "document") return "「" + f.name + "」 · " + f.count + " 行匹配"
  if (f.kind === "agenda")
    return (
      { demo: "示例日程", export: "共享日程", mac: "Mac 日历", ics: "所选 .ics 日历副本" }[f.source] +
      " · " +
      f.window.date +
      " " +
      f.window.part +
      (f.availability?.choice ? " · 已选 " + chosenInterval(f).label : "")
    )
  return "「" + f.name + "」第 " + f.ordinal + " 项"
}
const brief = (r, index) => {
  const tag = "倒数第 " + (index + 1) + " 次"
  if (r.status === "held" || r.delivered === false) return tag + "　还没有已汇报的结果。"
  return tag + "　" + clock(r.at) + "　" + label(r)
}
const detail =
  /^(?:的)?(?:结果(?:是什么|怎么样|如何)?|情况|进度(?:如何|怎么样)?|怎么样了|完成了吗|有结果了吗|查到了吗|查的是什么|是什么|是哪一项|办完了吗|好了吗|查得怎么样了|做到哪了|到哪了|查的什么|呢)?(?:呢|呀|啊|来着)?$/
const currentAmount =
  /^(?:那|它|这个|那件|这件)?(?:现在|目前|如今|今天)(?:的)?(?:数量|库存)?(?:还)?(?:有多少个?|有几个|有几件|多少件|是多少|还有吗|几个|多少)$/
const field =
  /^(?:的)?(?:(?:品名|编号|货号|数量|来源|哪份清单|名字|叫什么|还有几个|有多少个?|有几个|有几件|多少件|数量是多少)(?:是|有)?(?:多少|什么|几个)?(?:呢|呀|来着|啊|吗)?|(?:那|这)?(?:前一场|后一场|第一场|第二场|前面那场|后面那场|两场|两件事|两个)?(?:会议|安排)?(?:是)?(?:谁约的|谁发起的|谁邀请的|几点开始|几点结束|重叠了?多久|冲突了?多久|重叠了?几分钟|撞了多久)(?:呢|呀|啊)?)$/
const documentField = (q) => documentQuestion(q.replace(/^的/, "")) !== null
const canAsk = (q) => detail.test(q) || field.test(q) || currentAmount.test(q) || documentField(q)
const typeName = (t) =>
  /清单|库存/.test(t) ? "list" : /日程|日历/.test(t) ? "agenda" : /文档|文件|笔记/.test(t) ? "document" : null
// Preserve whitespace and punctuation *inside* a filename. A description
// of a past read is never authorization to call the reader.
const sourcePrefix =
  /^(?:云熙[，, ]*)?(?:请|麻烦)?你?(?:帮我|给我|帮忙|替我)?(?:查看|看看|看一下|查一下|查查|回看|回顾一下|核对一下|查)?(?:一下)?(之前|先前|刚才|刚刚|上次|最近一次|昨天|前天|今天)(?:已经)?(?:查过|查到|查|核对过|核对)的\s*/
function bySource(text) {
  const prefix = sourcePrefix.exec(text)
  if (!prefix) return null
  const rest = text.slice(prefix[0].length)
  const doc = /^(.+?\.(?:md|markdown|txt|eml)[」』》”"]?)\s*(.*)$/iu.exec(rest)
  if (doc) {
    const name = doc[1].trim().replace(/^(?:「(.*)」|『(.*)』|《(.*)》|“(.*)”|"(.*)")$/, "$1$2$3$4$5")
    const ask = doc[2].replace(/[。？?！!，,~～\s]/gu, "")
    if (mailTitle.test(name) ? !canAsk(ask) && !mailIntent(ask) : !documentTitle.test(name) || !canAsk(ask)) return null
    const spec = { name, ask, kind: "document" }
    if (/^(?:昨天|前天|今天)$/.test(prefix[1])) spec.day = prefix[1]
    if (/^(?:上次|刚才|刚刚|最近一次)$/.test(prefix[1])) spec.newest = true
    return spec
  }
  const row =
    /^(.*?)(?:里|中|里的|中的|的)?\s*第\s*([0-9零一二三四五六七八九十两]+)\s*[件项条行个]\s*(.*)$/.exec(rest)
  if (!row) return null
  const ask = row[3].replace(/[。？?！!，,~～\s]/gu, "")
  const name = row[1].trim().replace(/^(?:「(.*)」|『(.*)』|《(.*)》|“(.*)”|"(.*)")$/, "$1$2$3$4$5")
  const ordinal = parseNumber(row[2])
  if (!ordinal || !canAsk(ask)) return null
  const spec = { ordinal, ask, kind: "list" }
  if (name && !/^(?:这份|那份|共享)?(?:库存|清单|物料表|物品表)$/.test(name)) {
    if (!title.test(name)) return null
    spec.name = name
  }
  if (/^(?:昨天|前天|今天)$/.test(prefix[1])) spec.day = prefix[1]
  if (/^(?:上次|刚才|刚刚|最近一次)$/.test(prefix[1])) spec.newest = true
  return spec
}
export function retrospective(text) {
  return (
    sourcePrefix.test(text) ||
    /(?:之前|上次|前次|先前|刚刚|昨天|前天)(?:查过|查到|查|核对过|核对)的|(?:回顾|回看|历史)(?:工作|查询|结果|记录)/.test(
      text,
    )
  )
}

// "我昨天让你查的" refers to the time of the request, not to the
// date or source of a fresh calendar read. Keep filenames byte-for-byte.
const delegatedDay =
  /^(?:云熙[，, ]*)?(?:(我|你)?(昨天|前天|今天|\d{4}-\d\d-\d\d)[，, ]*)(我|你)?(让你|请你|叫你|托你|帮我|替我|给我)?(?:帮我|替我|给我)?(查到|查过|查了|查|核对过|核对了|核对)(.*)$/
function datedRequest(text) {
  const m = delegatedDay.exec(text)
  if (!m || (m[1] && m[3])) return null
  const person = m[1] || m[3]
  if ((person === "我" && !/^(让你|请你|叫你|托你)$/.test(m[4])) ||
      (person === "你" && /^(让你|请你|叫你|托你)$/.test(m[4]))) return null
  const day = m[2]
  const rest = m[6].replace(/^[，, ]+/, "")
  const tail = rest.replace(/[。？?！!，,~～\s]/gu, "")
  const list = /^了?(?:的)?(?:些?什么|啥|哪些|哪几件|哪几项)(?:的)?(清单|库存|日程|日历|会议|文件|笔记|文档|工作|任务|事|东西)?(?:了|呢|呀|来着)?$/.exec(tail)
  if (list) return { day, kind: list[1] === "会议" ? "agenda" : typeName(list[1]), ask: "" }
  if (rest.startsWith("的")) {
    const canonical = day + "查" + rest
    const spec = bySource(canonical) ?? direct(day + "查" + tail)
    if (spec) return spec
    if (/吗|如何|怎么样|是什么|结果呢|查到了没|[?？]/.test(rest))
      return { unclear: true }
  }
  return null
}

// A title here selects an already delivered edition. Never pass a partial
// filename or an unrecognised suffix to the source reader as a fresh task.
function sheetHistory(text) {
  const m = /^(?:云熙[，, ]*)?(?:请|麻烦)?(?:帮我|给我)?(?:看一下|看看|查看|打开|找回|回看|翻出|调出|再看一下)?(?:我)?(上次|上一次|最近一次|之前|以前|最近|刚才|昨天|前天|今天|\d{4}-\d\d-\d\d)?(?:我让你|我请你|让你|请你|你帮我)?(?:整理过|整理|做过|做|生成过|生成|导出)?的?(?:那一?份|那一?版)?(?:《([^《》]+)》的?)?(?:会议纪要|会议|纪要)?(?:待办清单|待办事项清单|行动项清单|待办表|待办)(.*)$/.exec(text)
  if (!m || (!m[1] && !m[2])) return null
  if (m[2] && !documentTitle.test(m[2])) return { text: "请给出完整的纪要文件名，这次没有重新读取。", focus:0 }
  let ask = m[3].replace(/[。？?！!，,~～\s]/gu,"").replace(/^的/,"")
  const list = /^(?:有哪些版本|有哪几版|有几版|各个版本|都有哪些版本)$/.test(ask)
  if (list || /^(?:呢|在哪里|在哪|还在吗|找出来|给我看看|来着)?$/.test(ask)) ask = ""
  else if (!sheetQuery(ask)) return null
  const day = /^(?:昨天|前天|今天|\d{4}-)/.test(m[1]) ? m[1] : undefined
  const newest = !list && /^(?:上次|上一次|最近一次|刚才)$/.test(m[1])
  return { sheet:true, name:m[2], day, newest, ask }
}

// In a dated menu, "第一项" is a row number; "第一条记录" is a
// displayed entry. Never widen a failed selection to today's file.
function fromMenu(q, choices, entries) {
  if (!choices) return null
  const m = /^(?:那|就|看看|看)?第([零一二三四五六七八九十两0-9]+)(条记录|次查询|[项件行个条])(.*)$/.exec(q)
  if (!m || !canAsk(m[3])) return null
  const n = parseNumber(m[1])
  const matches = m[2].length > 1
    ? choices.slice(n - 1, n)
    : choices.filter((i) => entries[i].fact?.row && entries[i].fact.ordinal === n)
  if (matches.length !== 1)
    return { text: matches.length ? askWhich : "刚才列出的记录里没有这一项。可以按显示的倒数次数选。" }
  return { index: matches[0], ask: m[3] }
}

// The time of a search, the time of a decision and the calendar day of
// the interval may all differ. Do not infer one of them from another.
const choiceTime = /^(?:我|我们)?(今天|昨天|前天|\d{4}-\d\d-\d\d|上次|上一次|最近一次|刚才|刚刚|之前|这次)?(?:我|我们)?(?:选中|选好|选定|选择|选)(?:了|的是|的)?(?:那一?段|这一?段|那个|这个)?(?:空档|空闲时间|候选时间|时间段|时间|时段)?(?:是|在)?(?:哪一?段|第几段|几点(?:到几点)?|什么时间|什么时段|哪个时间段|哪一?个)?(?:呀|啊|呢|来着)?$/
const choiceVerb = /^(?:云熙)?(?:请|麻烦)?(?:帮我|给我|替我)?(再帮我|重新|再|复)?(?:查|核对|确认|看看|看)(?:一下|一遍)?/
const availableNow = /(?:现在|目前)?(?:还|仍然)?(?:有空|能用|空着|空闲|没被占用|空)(?:了|吗|呢|么)?$/
function choiceHistory(q, entries, store, now) {
  const menu = /^第([零一二三四五六七八九十两0-9]+)(?:条记录|次查询)(?:里)?(.+)$/.exec(q)
  const raw = menu ? menu[2] : q
  const verb = choiceVerb.exec(raw)
  const subject = raw.slice(verb?.[0].length ?? 0).replace(availableNow, "")
  // Asking us to look up a decision (even "重新核对我选的是几点")
  // does not authorize reading the calendar.
  const fresh = verb && (verb[1] || availableNow.test(raw)) &&
    !/几点|哪一?段|第几段|什么时间|什么时段|哪个/.test(subject)
  const parsed = choiceTime.exec(subject)
  const focused = store?.focus ?? 0
  const direct = !menu && /^(?:那|这)段(?:时间|空档)?$/.test(subject) &&
    (fresh || availableNow.test(raw)) && entries[focused]?.fact?.availability?.choice
  if (!direct && (!parsed || !/时间|空档|时段|几点|段|空闲/.test(raw))) return null
  if (!entries.length) return /空档|几点|时间段|时段/.test(raw) ? { text: missing } : null
  if (entries[0].held) return { text: withheld }
  const key = parsed?.[1]
  const chosen = (i) => {
    const r = entries[i]
    return r?.status === "done" && r.delivered !== false && r.fact?.availability?.choice
  }
  let index
  if (menu) {
    if (!store?.choices || key) return { text: askWhich }
    index = store.choices[parseNumber(menu[1]) - 1]
    if (!chosen(index)) return { text: "刚才列出的记录里，这一条没有已确认的时间选择。" }
  } else if (key === "这次") {
    if (!entries[0].fact?.availability) return { text: "当前任务没有可选时间。没有预约。" }
    if (!chosen(0)) return { text: "这次还没选定时间，也没有预约。", focus: undefined }
    index = 0
  } else if (!key && store?.focus && chosen(store.focus)) {
    index = store.focus
  } else {
    let day
    if (key && /^(今天|昨天|前天|\d)/.test(key)) {
      const d = new Date(now)
      if (/^\d/.test(key)) day = key
      else {
        d.setDate(d.getDate() - { 今天: 0, 昨天: 1, 前天: 2 }[key])
        day = localDate(d)
      }
    }
    let undated = false
    const matches = entries.flatMap((r, i) => {
      if (!chosen(i)) return []
      const at = r.fact.availability.pickedAt
      if (day && !at) undated = true
      return day && (!at || localDate(new Date(at)) !== day) ? [] : [i]
    })
    if (matches.length > 1 && (!key || key === "之前" || day))
      return { text: choiceText(entries, matches), focus: 0, choices: matches }
    index = matches[0]
    if (index === undefined) {
      if (undated) return { text: "旧记录没有记下选择日期，没法核实那天选了哪段。没有重新核对日程。" }
      if (!day && entries[0].fact?.availability) return { text: "还没选定时间，也没有预约。" }
      return { text: "保留的工作记录里没找到对应的时间选择。没有重新核对日程。" }
    }
  }
  const record = entries[index], f = record.fact
  if (fresh) return recheckInterval(f, now.getTime())
  const slot = chosenInterval(f)
  const source = { demo: "示例日程", export: "共享日程", mac: "Mac 日历", ics: "所选 .ics 日历副本" }[f.source]
  const later = index > 0 && entries[0].fact?.availability && !entries[0].fact.availability.choice &&
    !entries[0].fact.availability.exact && entries[0].delivered
  const command = index ? "重新核对我选的时间" : "重新核对我上次选的时间"
  const hint = now.getTime() >= slot.end ? "这段时间已过。" :
    now.getTime() > slot.start ? "这段时间已经开始。" :
    "没有重新核对现在是否空闲。" + (f.source === "export" ? "要复查可以说「" + command + "」。" : "")
  return {
    text: (later ? "这次没有新选择。" : "") + source + "里，你选的是 " + f.window.date + " " +
      slot.label + "（" + f.window.zone + "），第 " + f.availability.choice + " 段。没有预约。" + hint,
    focus: index || undefined,
  }
}

// The day names the lookup, not the calendar day being inspected.
// Collision checks must not enter the choices for a past gap search.
function gapHistory(q) {
  const m = /^(昨天|前天|今天|\d{4}-\d\d-\d\d|上次|上一次|最近一次|刚才|之前)(?:你帮我|你给我|我让你|我请你|你|我)?(?:查过|查到|查|找过|找到|找|核对过)的(?:那一?段|那些|那个)?(?:空档|空闲时间|候选时间)(?:是|有)?(?:哪一?段|哪几段|哪些|几点(?:到几点)?|什么时间|什么时段|结果)?(?:呢|来着)?$/.exec(q)
  if (!m) return null
  const dated = /^(?:今天|昨天|前天|\d)/.test(m[1])
  return { kind: "agenda", gap: true, ask: "", day: dated ? m[1] : undefined, newest: !dated && m[1] !== "之前" }
}
function direct(q) {
  if (
    /^(?:看看|回顾一下|查看|列出)?(?:最近|之前|近期|历史|以往|我的)?(?:的)?(?:工作记录|任务记录|查询记录|工作历史|历史查询)$/.test(
      q,
    ) ||
    /^(?:最近|之前|刚才)(?:你|我|都|咱们)?(?:(?:查过|查了)(?:什么|哪些)(?:工作|任务|事|查询|东西)?|(?:做过|做了|办了)(?:什么|哪些)(?:工作|任务|查询))(?:了|呢)?$/.test(
      q,
    )
  )
    return { list: true }
  // A recent lookup still names the latest job after casual chat.
  // Resolve it through the receipt gates, including holds and stale data.
  const recent = /^(?:刚才|刚刚|最新一次|最近一次|上次)(?:查|查到|查过|核对|核对过)的(?:那|这)一?[件项个条](.+)$/.exec(q)
  if (recent && (field.test(recent[1]) || currentAmount.test(recent[1])))
    return { index: 0, ask: recent[1] }
  const nth = /^倒数第([0-9一二三四五六七八九十两]+)(?:次|个|项|件|单)(?:的)?(?:查询|任务|工作)?(.*)$/.exec(q)
  if (nth && canAsk(nth[2])) return { index: parseNumber(nth[1]) - 1, ask: nth[2] }
  const order =
    /^(上上次|上一次|上一单|上一项|上一个|上一件|前一次|前一项|前一个|最新一次|最新|当前|现在的|这一次|这次)(?:的)?(查询|任务|工作|查的|那次查询)?(.*)$/.exec(
      q,
    )
  if (
    order &&
    !order[2] &&
    /^(?:前一个|上一个)$/.test(order[1]) &&
    /约的|邀请|发起|几点|会议|安排|场/.test(order[3])
  )
    return null
  if (order && (order[2] || /^上|^前|^最新一次/.test(order[1])) && canAsk(order[3]))
    return { index: order[1] !== "上一次" && /^上|^前/.test(order[1]) ? 1 : 0, ask: order[3] }
  const dated = /^(昨天|前天|今天)(?:的|那个|那件|那项|那次)?(.*)$/.exec(q)
  if (
    dated &&
    (/^(?:任务|工作|查询)?(?:的)?(?:进度如何|进度怎么样|查到了吗|有结果了吗|完成了吗|做到哪了|办完了吗|结果呢|结果是什么|查得怎么样了|查好了没|到哪了|办好了吗)$/.test(
      dated[2],
    ) ||
      (/编号|货号|数量|清单|有多少|有几个|多少件/.test(dated[2]) && field.test(dated[2])))
  )
    return { day: dated[1], ask: field.test(dated[2]) ? dated[2] : "" }
  const day =
    /^(昨天|前天|今天|\d{4}-\d\d-\d\d)(?:的)?(查的|查过的|查了|查过|办的|查到的|查询|工作|任务)(?:那件|那项|那个|这件|那次)?(?:的)?(清单|库存|日程|日历|文档|文件|笔记|任务|工作)?(.*)$/.exec(
      q,
    )
  if (day && (canAsk(day[4]) || /^(?:什么|哪些)(?:了)?$/.test(day[4])))
    return { day: day[1], kind: typeName(day[3]), ask: day[4].replace(/^(?:什么|哪些)(?:了)?$/, "") }
  const kind =
    /^(上次|上一次|之前|刚才|最近一次|最近|刚刚)(?:查的|查过的|核对的|那次|的)(?:那份|那个|那次)?(清单|库存|日程|日历|文档|文件|笔记)(.*)$/.exec(
      q,
    )
  if (kind && canAsk(kind[3])) return { kind: typeName(kind[2]), newest: true, ask: kind[3] }
  return null
}
// Reconstruct the same menu on demand, without persisting the user's words
// or adding another reply to the conversation on startup.
export function choiceText(entries, indices) {
  if (indices.every(i => entries[i].fact?.sheet?.id)) {
    const choices = indices.map((i, n) =>
      "第 " + (n + 1) + " 条记录　" + clock(entries[i].at) + "　" + label(entries[i]))
    return choices.join("\n") + "\n按整理时间从新到旧排列。可以说「看第二条记录」，再查看清单文件或改条件。"
  }
  if (indices.every(i => entries[i].fact?.availability?.choice)) {
    const choices = indices.map((i, n) => {
      const at = entries[i].fact.availability.pickedAt
      return "第 " + (n + 1) + " 条记录　" + (at ? clock(at) + " 选定　" : "") + label(entries[i])
    })
    return choices.join("\n") + "\n要看哪一次？可以说「第二条记录选的是几点」。"
  }
  const rows = indices.map((i) => brief(entries[i], i))
  const hint = indices.every((i) => entries[i].fact?.row)
    ? "要看哪一次？可以按清单序号问我，也可以说「第一条记录的结果」。"
    : askWhich
  return rows.join("\n") + "\n" + hint
}

function historical(r, ask) {
  if (r.status === "held" || r.delivered === false) return withheld
  const when = clock(r.at)
  if (!r.fact) return when + " 的记录里，" + states[r.status]
  const f = r.fact
  if (currentAmount.test(ask)) return notCurrent
  const question = ask.replace(/^的/, "")
  const answer = detail.test(ask)
    ? summary(f)
    : followup(question, { fact: f, reply: summary(f) })?.replace(/^刚查到的/, "当时的")
  if (!answer) return when + " 查的是" + label(r) + "，没有你问的这个字段。"
  return when + " 的核对记录里，" + answer.replace(/^上次核对时，/, "")
}

// Index zero is the actual latest job. A persisted focus of zero instead
// means that the owner needs to choose between multiple results.
export function historyQuestion(text, store, current, now, turn, reviewSheet) {
  if (text.length > 200) return null
  const q = text.trim().replace(/[。？?！!，,~～\s]/gu, "")
  const earlier = store?.earlier ?? []
  const entries = current ? [current, ...earlier] : []
  const choice = choiceHistory(q, entries, store, now)
  if (choice) return choice
  let spec = sheetHistory(text) ?? bySource(text) ?? gapHistory(q) ?? datedRequest(text) ?? direct(q) ?? fromMenu(q, store?.choices, entries)
  if (spec?.unclear) return { text: "没能确定你想回看哪一项。这次没有重新查，可以问我「最近查了哪些」。" }
  if (spec?.text) return spec
  if (!spec && turn?.field && store?.focus) spec = { index: store.focus, ask: turn.field }
  if (!spec && turn?.field && (!current?.delivered || current.status !== "done")) return null
  if (!spec && current && (!current.lastSpoken || store?.focus !== undefined)) {
    // A bare row reference belongs to the selected list. A matching ordinal
    // elsewhere is not sufficient to switch the conversation to another file.
    if (turn && (turn.read || turn.retry || turn.error || turn.decline)) return null
    const ordinal = /^(?:之前查的|上次查的|刚才查的)?第([一二三四五六七八九十两0-9]+)[件项条个行](.*)$/.exec(q)
    if (ordinal && current.kind !== "table" && field.test(ordinal[2]) && !/场|会议|重叠|邀请|谁约|几点/.test(ordinal[2])) {
      const n = parseNumber(ordinal[1])
      if (earlier.some((r) => r.fact?.ordinal === n)) {
        if (turn?.offer) {
          if (!earlier.some((r) => r.fact?.ordinal === n && r.fact?.name === turn.offer.name)) return null
          spec = { ordinal: n, name: turn.offer.name, ask: ordinal[2] }
        } else spec = { ordinal: n, ask: ordinal[2] }
      }
    }
    if (!spec && turn?.offer) return null
    if (!spec && currentAmount.test(q) && (store?.focus || current.fact?.row)) return { text: notCurrent }
    if (!spec && store?.focus !== undefined) {
      const ask = q.replace(/^(?:那个|它|这个|那件|那项|那场|这件|这项|这场|那条|那)/, "")
      const r = earlier[store.focus - 1]
      if (
        field.test(ask) ||
        documentField(ask) ||
        (r?.fact && (r.fact.sheet ? sheetQuery(q) : followup(q, { fact: r.fact })) && !/任务|工作|进度|查询|刚才/.test(q))
      ) {
        if (!r) return { text: askWhich }
        spec = { index: store.focus, ask: field.test(ask) || documentField(ask) ? ask : q }
      }
    }
  }
  if (!spec) return null
  if (!entries.length) {
    if (!/查|工作|任务|进度|清单|日程|编号|货号|库存/.test(q)) return null
    return { text: missing }
  }
  if (current.held) return { text: withheld }
  if (spec.list) return { text: entries.map(brief).join("\n"), focus: 0 }
  let index = spec.index
  if (index === undefined) {
    let date = spec.day
    if (date && !/^\d/.test(date)) {
      const d = new Date(now)
      d.setDate(d.getDate() - { 今天: 0, 昨天: 1, 前天: 2 }[date])
      date = localDate(d)
    }
    const matches = entries.flatMap((r, i) => {
      if (r.status === "held" || r.delivered === false) return []
      if (date && localDate(new Date(r.at)) !== date) return []
      if (spec.sheet && !r.fact?.sheet?.id) return []
      if (spec.gap && !r.fact?.availability) return []
      if (spec.name && r.fact?.name !== spec.name) return []
      if (spec.ordinal && r.fact?.ordinal !== spec.ordinal) return []
      if (spec.kind && (r.kind === "table" ? "list" : r.kind ?? (r.fact?.row ? "list" : null)) !== spec.kind) return []
      return [i]
    })
    if (matches.length > 1 && !spec.newest)
      return {
        text: date || spec.sheet ? choiceText(entries, matches) : matches.map((i) => brief(entries[i], i)).join("\n") + "\n" + askWhich,
        focus: 0,
        ...(date || spec.sheet ? { choices: matches } : {}),
      }
    index = matches[0]
  }
  const r = entries[index]
  if (!r) return { text: missing, focus: 0 }
  if (!index && !r.delivered) return { latest: true, ask: spec.ask, focus: undefined }
  if (r.status === "held") return { text: "那次没有已经送达的回执，没法提供数字。", focus: 0 }
  if (r.fact?.sheet?.id && reviewSheet && (detail.test(spec.ask) || sheetQuery(spec.ask))) {
    const answer = reviewSheet(r.fact, detail.test(spec.ask) ? "" : spec.ask)
    if (!answer) return { text: "无法核对原纪要和清单文件，文件可能已经变化。请重新指定纪要。", focus: 0 }
    return { text: clock(r.at) + " 整理的清单\n" + answer, focus: index || undefined }
  }
  return {
    text: historical(r, spec.ask),
    focus: index || undefined,
    ...(r.fact?.brief ? { briefQuestion: spec.ask.replace(/^的/, "") } : {}),
  }
}
