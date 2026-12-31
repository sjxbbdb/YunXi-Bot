// DSH receives anonymous time slots. Titles, organizers and calendar coverage remain local.
import {
  availabilityEdit, availabilityFact, availabilityFollowup, availabilityRequest, availabilitySummary, availableRanges, coverageIssue, cutoff,
  checkedInterval, slotPrompt, validAvailability,
} from "./availability.js"
import path from "node:path"
import { calendarDay, readCalendarFile } from "./local/calendar-file.js"
import { readSource, digest } from "./work-source.js"

function requireValue(ok) {
  if (!ok) throw Error("invalid agenda")
}
const minute = 60000
function instant(text) {
  requireValue(
    typeof text === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.000)?(?:Z|[+-]\d\d:\d\d)$/.test(text),
  )
  const t = Date.parse(text)
  requireValue(Number.isFinite(t))
  const [year, month, day] = text.slice(0, 10).split("-").map(Number)
  requireValue(day >= 1 && day <= new Date(Date.UTC(year, month, 0)).getUTCDate() && +text.slice(11, 13) < 24)
  return t
}
function label(text, size) {
  requireValue(typeof text === "string" && !/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(text))
  text = text.trim()
  requireValue(text && text.length <= 500)
  if (/(?:api[ _-]?key|token|bearer|密码|口令|密钥|authorization)\s*[:=： ]/i.test(text)) return "已隐藏"
  return text.length <= size ? text : text.slice(0, size - 1) + "…"
}
function shared(home) {
  return readSource(path.join(home, "work", "agenda"), "日程.json")
}
// Store only the union of that day's busy minutes in the existing work
// checkpoint. Unlike a shared file, this snapshot cannot be refreshed by path.
function copyHash({ date, zone, busy }) {
  requireValue(Array.isArray(busy) && busy.length <= 200)
  let end = -1
  for (const span of busy) {
    requireValue(Array.isArray(span) && span.length === 2 && span.every(Number.isInteger) &&
      span[0] > end && span[0] < span[1] && span[1] <= 1440)
    end = span[1]
  }
  return digest(JSON.stringify([date, zone, busy]))
}
export function validCopy(fact) {
  try {
    return fact.source === "ics" && copyHash(fact.window) === fact.hash
  } catch {
    return false
  }
}
function loadAgenda(home, plan, expectedHash) {
  if (plan.source !== "ics") {
    const { records, hash } = shared(home)
    if (expectedHash && hash !== expectedHash) throw Error("changed agenda")
    return select(records, plan, hash)
  }
  const hash = copyHash(plan)
  const midnight = new Date(plan.date + "T00:00:00")
  const tomorrow = new Date(midnight)
  tomorrow.setDate(tomorrow.getDate() + 1)
  const lo = instant(plan.start), hi = instant(plan.end)
  requireValue(plan.availability && plan.expectSource === "ics" && (!expectedHash || expectedHash === hash) &&
    plan.zone === Intl.DateTimeFormat().resolvedOptions().timeZone && midnight.getHours() === 0 &&
    tomorrow - midnight === 1440 * minute && lo >= +midnight && hi <= +tomorrow && lo < hi)
  const slots = copySlots(plan.busy, +midnight, lo, hi)
  return { source: "ics", hash, slots, unavailable: [], allDay: 0, truncated: false }
}
function copySlots(busy, midnight, lo, hi) {
  return busy.map(([start, end]) => ({
    from: Math.max(lo, midnight + start * minute), to: Math.min(hi, midnight + end * minute),
  })).filter(row => row.from < row.to)
}

// Verify both the chosen source and a later exact answer against the busy
// minutes, including when an old receipt is loaded from the local archive.
function verifiedCopyRanges(f, from, until) {
  const { date, zone, busy } = f.window
  const { midnight } = calendarDay(date, zone)
  if (from < midnight || until > midnight + 1440 * minute || from % minute || until % minute) return false
  const slots = copySlots(busy, midnight, from, until)
  const a = f.availability
  if (a.exact && busy.some(([lo, hi]) => midnight + lo * minute < from || midnight + hi * minute > until)) return false
  const ranges = availableRanges({ slots }, { ...f.window, availability: a }, a.checkedAt)
  return a.total === ranges.length && ranges.slice(0, 5).every(([lo, hi], i) =>
    a.ranges[i][0] === lo && a.ranges[i][1] === hi)
}

export function fileAgenda(home, attachment, text, now, exact) {
  const plan = exact ?? (text.length <= 180 && availabilityRequest(text, now))
  if (!plan?.availability || plan.source !== "shared" || /共享|示例/.test(text))
    return { error: "所选日历仅用于查询空档。请单独说日期和时长，例如「明天下午有连续45分钟的空档吗」。" }
  try {
    let busy = readCalendarFile(attachment, plan)
    if (exact) {
      // A new file only grants a check of the selected interval. Discard
      // meetings outside it before the plan reaches a job or a receipt.
      const { midnight } = calendarDay(plan.date, plan.zone)
      const lo = (instant(plan.start) - midnight) / minute
      const hi = (instant(plan.end) - midnight) / minute
      busy = busy.map(([a, b]) => [Math.max(lo, a), Math.min(hi, b)]).filter(([a,b]) => a < b)
    }
    const copy = { ...plan, source: "ics", expectSource: "ics", busy }
    const { hash } = loadAgenda(home, copy)
    return makeAgenda(home, copy, undefined, hash)
  } catch (error) {
    return { error: error?.name === "CalendarFileError" ? error.message : "无法核实所选日历副本，请检查文件格式、时区和日期。没有查询或预约。" }
  }
}
function select(data, plan, hash) {
  const lo = instant(plan.start),
    hi = instant(plan.end)
  requireValue(lo < hi && hi - lo <= 26 * 60 * minute)
  const native = plan.source === "mac"
  if (!native) {
    requireValue(data?.version === 1 && ["demo", "export"].includes(data.source))
    requireValue(instant(data.from) <= lo && instant(data.until) >= hi)
  }
  requireValue(Array.isArray(data.items) && data.items.length <= 200 && typeof data.truncated === "boolean")
  const missed = native ? [] : data.unavailable
  requireValue(Array.isArray(missed) && missed.length <= 50)
  const slots = []
  let allDay = 0
  for (const event of data.items) {
    const start = instant(event.start),
      end = instant(event.end)
    requireValue(end > start)
    for (const key of ["busy", "cancelled", "all_day"])
      if (Object.hasOwn(event, key)) requireValue(typeof event[key] === "boolean")
    if (end <= lo || start >= hi || event.busy === false || event.cancelled === true) continue
    if (event.all_day) {
      allDay++
      continue
    }
    const from = Math.max(start, lo),
      to = Math.min(end, hi)
    requireValue((to - from) % minute === 0 && from % minute === 0)
    slots.push({
      title: label(event.title || "未命名日程", 40),
      start,
      end,
      from,
      to,
      organizer:
        !native && event.organizer != null && event.organizer !== "" ? label(event.organizer, 30) : null,
    })
  }
  slots.sort((x, y) => x.start - y.start || x.end - y.end || x.title.localeCompare(y.title))
  const unavailable = missed.slice(0, 3).map((s) => label(s, 20))
  if (missed.length > 3) unavailable.push("另 " + (missed.length - 3) + " 份日历")
  return {
    source: native ? "mac" : data.source,
    hash: hash ?? digest(JSON.stringify({ slots, allDay, truncated: data.truncated })),
    slots,
    unavailable,
    allDay,
    truncated: data.truncated,
  }
}

// Count every overlapping pair in the requested half-open interval, including containing events.
function analyze(s, plan) {
  let conflicts = 0,
    pair = "none",
    minutes = 0,
    events = s.slots.slice(0, 2)
  for (let j = 1; j < s.slots.length; j++) {
    const b = s.slots[j]
    for (let i = 0; i < j; i++) {
      const a = s.slots[i]
      const length = Math.min(a.to, b.to) - Math.max(a.from, b.from)
      if (length <= 0) continue
      if (!conflicts) {
        pair = i + 1 + "-" + (j + 1)
        minutes = length / minute
        events = [a, b]
      }
      conflicts++
    }
  }
  const { slots, ...meta } = s
  return {
    kind: "agenda",
    ...meta,
    window: { start: plan.start, end: plan.end, date: plan.date, part: plan.part, zone: plan.zone },
    events,
    count: slots.length,
    conflicts,
    pair,
    minutes,
  }
}
function evidence(s, plan) {
  // Avoid exposing any other calendar fields, even to a local Worker.
  const lo = instant(plan.start)
  const spans = s.slots.map((a, i) => [i + 1, (a.from - lo) / minute, (a.to - lo) / minute])
  return { count: spans.length, intervals: spans }
}
// An unqualified "再查一次" or "改成半小时" is only an instruction
// immediately after the matching failure, never after a private exchange.
const gapTarget = "(?:(?:刚才|上次|之前)(?:查过|查|找)?的?)?(?:那个|那次|那段)?(?:共享日程的?)?(?:空档|空闲时间)"
const repeatAction = "(?:重新查一下|重新查查|重新查|重查一下|重查|再查一遍|再查一次|再查一下|再试一次|重试)"
const sameTerms = "(?:按|照)(?:原来|原|刚才|上次|之前)的?条件"
const directRetry = new RegExp("^(?:" + gapTarget + "(?:" + sameTerms + ")?" + repeatAction +
  "|(?:" + sameTerms + ")?" + repeatAction + gapTarget + ")吧?$")
const shortRetry = new RegExp("^(?:" + sameTerms + ")?" + repeatAction + "吧?$")
const targetPrefix = new RegExp("^" + gapTarget)
export function gapRetryRequest(text, adjacent, recovering) {
  if (text.length > 80 || /[\r\n]/.test(text)) return null
  const q = text.replace(/[，, 　]/g, "").replace(/[！!。]+$/, "")
    .replace(/^(?:云熙)?(?:请|麻烦)?你?(?:帮我|给我|替我)?/, "")
  if (directRetry.test(q) || (adjacent && shortRetry.test(q))) return {}
  if (/[0-9][，,][0-9]/.test(text)) return null
  const change = q.replace(targetPrefix, "")
  if (recovering && (adjacent || change !== q) && availabilityEdit(change)) return { change }
  return null
}

// A retry is a new read of the same shared source. Resolve the saved
// absolute day in the current time zone, never a relative word like 明天.
export function retryAvailability(home, question, now, change) {
  const { minutes, lower } = question.availability
  const plan = availabilityRequest(change ?? ("改成" + minutes + "分钟"), now, question)
  if (plan?.error) return plan
  if (!plan || plan.source !== (question.source === "ics" ? "ics" : "shared") || plan.date !== question.window.date ||
      plan.part !== question.window.part || plan.zone !== question.window.zone ||
      plan.expectSource !== question.source || !plan.availability ||
      (!change && (plan.availability.minutes !== minutes || plan.availability.lower !== lower)))
    return { error: "无法核实原时段。请重新指定日期、时段和时长。" }
  try {
    const { source, hash } = loadAgenda(home, plan, question.hash)
    if (source === question.source) {
      // A new export may contain different events. Pin this attempt to the
      // current version and let the Worker establish new evidence.
      return makeAgenda(home, plan, undefined, hash)
    }
  } catch {}
  if (question.source === "ics") return { error: "未能核实上次的日历副本，请重新选文件。" }
  return { error: "共享日程的来源已变化，或无法核实原时段。请重新指定要查的日程。" }
}

export function makeAgenda(home, plan, nativeRead, expectedHash) {
  const native = plan.source === "mac"
  if (native && !nativeRead)
    return { error: "没有启用系统日历读取。这次没有访问你的日历，也没有拿示例替代。" }
  let first, failed, initialRead, checkedAt
  const read = async (signal) => {
    if (native) {
      const data = await nativeRead({ start: plan.start, end: plan.end }, signal)
      return select(data, plan)
    }
    return loadAgenda(home, plan, expectedHash)
  }
  return {
    kind: "agenda",
    label: plan.availability?.exact
      ? (plan.source === "ics" ? "所选 .ics 日历副本" : "共享日程") + " · 复查 " + plan.date + " " + checkedInterval(plan, plan.availability.minutes)
      : (native ? "Mac 日历" : plan.source === "ics" ? "所选 .ics 日历副本" : "共享日程") +
      " · " +
      plan.date +
      " " +
      plan.part +
      (plan.availability?.lower ? " " + cutoff({ window: plan, availability: plan.availability }) : "") +
      (plan.availability ? " · 找 " + plan.availability.minutes + " 分钟空档" : ""),
    prompt: plan.availability
      ? slotPrompt
      : "只做一次只读日程冲突检查。调用 yunxi_read_record 获取授权时间段的匿名日程。intervals 每项依次是序号、起始分钟、结束分钟，区间左闭右开，首尾相接不算冲突。按第二个序号从小到大，再按第一个序号从小到大，找出第一对冲突，重叠分钟为较早结束减较晚开始。只返回一行 JSON，恰好三个键：count 为工具的记录总数，pair 为较小序号和较大序号用短横线连接的字符串，minutes 为该对重叠的整数分钟。没有冲突时 pair 用字符串 none，minutes 用整数 0。不要解释。",
    async read(signal) {
      try {
        // Repeated tool calls stay on one snapshot. Only the host can request a fresh verification.
        const s = await (initialRead ??= read(signal))
        if (first && first.hash !== s.hash) throw Error("changed")
        first = s
        if (plan.availability) {
          checkedAt ??= Date.now()
          failed = coverageIssue(s, plan, checkedAt)
          const ranges = failed ? [] : availableRanges(s, plan, checkedAt)
          return { count: ranges.length, ranges: ranges.slice(0, 5) }
        }
        return evidence(s, plan)
      } catch {
        failed = native
          ? "系统日历未就绪或读取不完整，我没有改动日历。"
          : plan.source === "ics" ? "无法核实所选日历副本，请重新选择文件。没有预约。"
          : "没有拿到覆盖这个时段的完整日程文件。请检查共享日期范围和格式。"
        throw Error("已授权的日程不可用，停止查询。")
      }
    },
    // This is a local plan, never an availability fact. A correction cannot
    // implicitly authorize a second read of a personal calendar.
    reviseAvailability(text, now) {
      if (native || !plan.availability || plan.availability.exact || failed) return null
      let source
      try {
        source = loadAgenda(home, plan, expectedHash)
        if (first && first.hash !== source.hash) return null
      } catch {
        return null
      }
      if (coverageIssue(source, plan, now.getTime())) return null
      const { date, part, zone, availability } = plan
      const window = { date, part, zone, ...(source.source === "ics" ? { busy: plan.busy } : {}) }
      const prior = { source: source.source, window, availability }
      const next = availabilityRequest(text, now, prior)
      if (!next?.availability || next.expectSource !== prior.source || next.source !== plan.source ||
          next.start !== plan.start || next.end !== plan.end || next.zone !== zone ||
          (next.availability.minutes === availability.minutes && next.availability.lower === availability.lower))
        return null
      return {
        lookup: makeAgenda(home, next, undefined, source.hash),
        proof: { kind: "agenda", source: source.source, hash: source.hash, window },
      }
    },
    // Preserve the question, plus anonymous busy minutes for an imported
    // copy. Never save event details, raw chat or unverified candidate slots.
    recoveryQuestion() {
      if (native || !plan.availability || plan.availability.exact) return
      try {
        const { source, hash } = loadAgenda(home, plan, expectedHash)
        if (plan.expectSource && source !== plan.expectSource) return
        expectedHash = hash
        const { date, part, zone } = plan
        const { minutes, lower } = plan.availability
        const window = { date, part, zone }
        if (source === "ics") return { source, hash, window: { ...window, busy: plan.busy }, availability: { minutes, lower } }
        return { source, window, availability: { minutes, lower } }
      } catch {
        // No verified shared source means no shorthand retry.
        return
      }
    },
    // An incomplete shared calendar can preserve the question, never any candidate times.
    missingCoverage() {
      if (native || !plan.availability || plan.availability.exact || !first || !failed || !checkedAt ||
          (plan.expectSource && plan.expectSource !== first.source) ||
          !(first.truncated || first.unavailable.length || first.allDay) ||
          Date.parse(plan.end) <= checkedAt || !currentAgenda(home, first)) return null
      const { date, part, zone, availability } = plan
      return { source: first.source, window: { date, part, zone }, availability: { ...availability } }
    },
    failure: () => failed ?? (plan.availability ? "空档回执和日程没有核对上，暂时不能确认时间。没有预约。" : undefined),
    check(value) {
      if (
        failed ||
        !first ||
        !value ||
        typeof value !== "object" ||
        Array.isArray(value) ||
        Object.keys(value).length !== 3
      )
        return null
      if (plan.availability) {
        const f = availabilityFact(first, plan, checkedAt, value)
        return f && currentAgenda(home, f) ? f : null
      }
      const fact = analyze(first, plan)
      if (fact.count !== value.count || fact.minutes !== value.minutes || fact.pair !== value.pair)
        return null
      if (!native && !currentAgenda(home, fact)) return null
      return fact
    },
    async recheck(fact, signal) {
      try {
        return (await read(signal)).hash === fact.hash
      } catch {
        return false
      }
    },
  }
}
export function currentAgenda(home, fact) {
  // Native data is verified on demand at completion. Reopening history never accesses a personal calendar.
  if (fact.source === "mac") return true
  if (fact.source === "ics") return validCopy(fact)
  try {
    return shared(home).hash === fact.hash
  } catch {
    return false
  }
}

export function validAgenda(f) {
  try {
    requireValue(
      f?.kind === "agenda" && ["demo", "export", "mac", "ics"].includes(f.source) && /^[0-9a-f]{64}$/.test(f.hash),
    )
    const w = f.window
    const from = instant(w.start),
      until = instant(w.end)
    requireValue(until > from && until - from <= 26 * 60 * minute && /^\d{4}-\d{2}-\d{2}$/.test(w.date))
    requireValue(
      ["全天", "凌晨", "早上", "上午", "中午", "下午", "晚上"].includes(w.part) &&
        typeof w.zone === "string" &&
        w.zone.length <= 70,
    )
    new Intl.DateTimeFormat("zh-CN", { timeZone: w.zone })
    if (f.source === "ics" && (!f.availability || !validCopy(f))) return false
    if (Object.hasOwn(f, "availability")) return validAvailability(f, from, until) &&
      (f.source !== "ics" || verifiedCopyRanges(f, from, until))
    for (const n of [f.count, f.conflicts, f.minutes, f.allDay])
      requireValue(Number.isSafeInteger(n) && n >= 0)
    requireValue(f.count + f.allDay <= 200 && f.conflicts <= (f.count * (f.count - 1)) / 2)
    requireValue(
      typeof f.truncated === "boolean" &&
        Array.isArray(f.unavailable) &&
        f.unavailable.length <= 4 &&
        f.unavailable.every((n) => label(n, 20) === n),
    )
    requireValue(Array.isArray(f.events) && f.events.length === Math.min(f.count, 2))
    for (const e of f.events) {
      requireValue(
        label(e.title, 40) === e.title && (e.organizer === null || label(e.organizer, 30) === e.organizer),
      )
      requireValue(
        [e.start, e.end, e.from, e.to].every(Number.isSafeInteger) &&
          e.from === Math.max(from, e.start) &&
          e.to === Math.min(until, e.end) &&
          e.from < e.to,
      )
    }
    if (!f.conflicts) return f.pair === "none" && f.minutes === 0
    const [a, b] = f.events
    const [i, j] = f.pair.split("-").map(Number)
    return (
      i >= 1 &&
      i < j &&
      j <= f.count &&
      f.pair === i + "-" + j &&
      f.minutes > 0 &&
      Math.min(a.to, b.to) - Math.max(a.from, b.from) === f.minutes * minute
    )
  } catch {
    return false
  }
}
function clock(t, zone) {
  return new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone: zone,
  }).format(t)
}
function span(f) {
  const [a, b] = f.events
  return clock(Math.max(a.from, b.from), f.window.zone) + "–" + clock(Math.min(a.to, b.to), f.window.zone)
}
export function agendaSummary(f) {
  if (f.availability) return availabilitySummary(f)
  const where = { demo: "示例日程", export: "共享日程", mac: "上次核对的 Mac 日历" }[f.source]
  const w = f.window
  const [a, b] = f.events
  let reply = where + "里，" + w.date + " " + w.part
  if (f.conflicts) {
    reply += f.conflicts > 1 ? "有 " + f.conflicts + " 对安排重叠。第一对是" : "有两件事撞上了。"
    reply += "「" + a.title + "」和「" + b.title + "」在 " + span(f) + " 重叠了 " + f.minutes + " 分钟。"
  } else {
    reply += "，已查到 " + f.count + " 项定时安排，没发现时间冲突。"
    if (a) reply += "「" + a.title + "」" + clock(a.start, w.zone) + " 开始。"
    if (b) reply += "「" + b.title + "」" + clock(b.start, w.zone) + " 开始。"
    if (f.count > 2) reply += "另有 " + (f.count - 2) + " 项。"
  }
  if (f.allDay) reply += "另有 " + f.allDay + " 项全天安排没计入重叠。"
  if (f.unavailable.length) reply += f.unavailable.join("、") + "没查到。"
  if (f.truncated) reply += "返回内容被截断，可能还有遗漏。"
  if (f.source === "mac") reply += "只覆盖本机可见的已同步日历。"
  return reply + "我没改日历。"
}
export function agendaFollowup(text, f) {
  if (f.availability) return availabilityFollowup(text, f)
  const q = text.trim().replace(/[？?。，！!，,~～\s]/g, "")
  if (
    /^(?:那|这|刚才)?(?:两个|两件事|俩|两场)?(?:到底|一共)?(?:撞了|重叠了?|冲突了?)(?:多久|多长时间|几分钟|多少分钟|多长|在哪个时间段)(?:呢|啊)?$/.test(
      q,
    )
  )
    return f.conflicts
      ? "刚查到的第一对在 " + span(f) + " 重叠 " + f.minutes + " 分钟。"
      : "已查到的定时安排里没发现重叠。"
  if (/^(?:哪些|哪几个|哪个)日历没(?:看到|查到|查|读到)(?:呢)?$/.test(q))
    return f.unavailable.length
      ? f.unavailable.join("、") + "没查到。"
      : "数据源没列出缺失的日历，我不能保证全部都查到了。"
  const m =
    /^(?:那|刚才)?(前面那个|前一个|前一场|前面那场|第一个|第一场|后面那个|后一个|后面那场|后面那件|后一场|第二个|第二场|那个|这场|这两个|这两场)?(?:会议|安排|会)?(?:的)?(?:是)?(谁约的|谁发起的|谁邀请的|谁组织的|谁定的|邀请人是谁|发起人是谁|几点开始|几点结束|叫什么|是什么|几点)(?:呀|啊|呢|来着)?$/.exec(
      q,
    )
  if (!m || (!m[1] && !m[2].includes("谁"))) return null
  const [, which, ask] = m
  if (!f.events.length) return "这段时间我没查到定时安排。"
  if ((!which || which === "那个" || which === "这场") && f.events.length > 1)
    return "你问的是前面那场，还是后面那场？"
  const selected = which?.startsWith("这两") ? f.events : [f.events[/^(?:后|第二)/.test(which ?? "") ? 1 : 0]]
  return selected
    .map((e) => {
      if (!e) return "上次没查到第二场。"
      if (ask.includes("谁"))
        return (
          "「" +
          e.title +
          "」" +
          (e.organizer ? "是" + e.organizer + "约的。" : "没写邀请人，我不知道是谁约的。")
        )
      if (ask.includes("几点"))
        return (
          "「" +
          e.title +
          "」" +
          clock(ask === "几点结束" ? e.end : e.start, f.window.zone) +
          (ask === "几点结束" ? " 结束。" : " 开始。")
        )
      return "「" + e.title + "」。"
    })
    .join("")
}
