// A request for a continuous block is a different question from a collision
// check. Only consume a complete read-only request, including every qualifier.
import { calendarRequest } from "./local-time.js"

const minute = 60000
const period = /凌晨|早上|上午|中午|下午|晚上|全天/g
const date = /今天|今日|明天|明日|后天|(?:\d{4}年)?\d{1,2}月\d{1,2}[号日]/g
const duration = /([0-9一二三四五六七八九十两]{1,4})(分钟|分|个半小时|个?小时半?)|半个?小时/g
const after =
  /([0-9零一二三四五六七八九十两]{1,3})(点|[:：])([0-9零一二三四五六七八九十两半]{0,3})分?(?:以后|之后|起)/g
const free = /空出|腾出|抽出|空闲|空[档挡当]|空余|有空|空着|空白时间|空一段|连续|能放下/
const command =
  /^(?:云熙)?(?:请|麻烦)?你?(?:再)?(?:帮我|给我|替我|帮忙)?(?:找一下|找找|找|查一下|查查|查看|查询|查|看看|看一下|看|核对一下|核对)/
const revise = /^(?:那就|那|再)?(?:改成|换成|改为|换为|调整为|能放下|能不能放下|如果是|那就|只看|只找|改到)/
const clarification = {
  error: "请把日期、时段和需要的连续时长说清楚，例如「明天下午有连续 45 分钟的空档吗」。这次没有查询或预约。",
}
const readOnly = { error: "这里只能找空档，没有预约、修改或发送。请单独说要查的日期、时段和时长。" }
const digits = "零一二三四五六七八九"
function num(text) {
  if (/^\d+$/.test(text)) return Number(text)
  const s = text.replace("两", "二")
  if (s.length === 1 && digits.includes(s)) return digits.indexOf(s)
  const d = /^([一二三四五六七八九]?)十([一二三四五六七八九]?)$/.exec(s)
  return d ? (d[1] ? digits.indexOf(d[1]) : 1) * 10 + (d[2] ? digits.indexOf(d[2]) : 0) : NaN
}
function lengthOf(match) {
  if (!match[1]) return 30
  const n = num(match[1])
  return match[2].includes("小时") ? n * 60 + (match[2].includes("半") ? 30 : 0) : n
}

function offset(bound, plan) {
  const [, h, sep, m] = bound
  let hour = num(h)
  const mins = m === "半" ? 30 : m ? num(m) : 0
  if (sep !== "点" && !/^\d{2}$/.test(m)) return NaN
  if (sep === "点" && hour > 0 && hour < 12) {
    if (["中午", "下午", "晚上"].includes(plan.part)) hour += 12
    if (plan.part === "全天") return NaN
  }
  if (!(hour >= 0 && hour < 24 && mins >= 0 && mins < 60)) return NaN
  const start = new Date(plan.start)
  const time = new Date(start.getFullYear(), start.getMonth(), start.getDate(), hour, mins)
  if (time.getHours() !== hour || time.getMinutes() !== mins) return NaN
  return (time - start) / minute
}

// A conversational “以后” by itself does not identify a clock bound.
export function availabilityEdit(text) {
  const q = text.replace(/[\s，,。？?！!~～]/gu, "")
  return /^(?:那就|那|再)?(?:改成|换成|改为|换为|调整为|只看|只找|改到)/.test(q) &&
    Boolean(q.match(duration) || q.match(after))
}

export function availabilityRequest(text, now, prior) {
  const previous = prior?.availability
  let q = text
    .replace(/[\s，,。？?！!~～]/gu, "")
    .replace(/([今明])([早晚])/g, (_, d, t) => d + "天" + (t === "早" ? "早上" : "晚上"))
  if (
    /[「“"'『]/.test(q) ||
    /^(?:不用|不要|你有空|你什么时候|你明天|明天你|先别|别|上次|之前|刚才|我说|他说|她说)/.test(q)
  )
    return null
  const explicit = command.test(q)
  const dates = q.match(date) ?? []
  const parts = q.match(period) ?? []
  const times = [...q.matchAll(after)]
  // Remove the bound first: the 分 in 三点二十分以后 is not a duration.
  const withoutBound = q.replace(after, "")
  const lengths = [...withoutBound.matchAll(duration)]
  // A trip duration followed by 呢 stays in chat even after a gap search.
  const trip = /路上|路程|坐车|坐地铁|打车|开车|骑车|走路|出门|出发|动身|提前.+到/.test(q)
  const changing = previous && (revise.test(q) || times.length || (lengths.length && /呢$/.test(q) && !trip))
  if (
    !changing &&
    !(
      free.test(q) &&
      (lengths.length || /空[档挡当]|空出|空闲|腾出|抽出/.test(q)) &&
      (explicit || /^(?:我)?(?:今|明|后天|\d+年|\d+月|能放下)/.test(q))
    )
  )
    return null
  if (
    changing &&
    !lengths.length &&
    !free.test(q) &&
    (!times.length ||
      !/^(?:只看|只找|改到|改成|那|就|从)?(?:凌晨|早上|上午|中午|下午|晚上|全天)?(?:呢|吧)?$/.test(
        withoutBound,
      ))
  )
    return null
  if (/我的|个人日历|真实/.test(q)) return { error: "请明确要查共享日程还是 Mac 系统日历。这次没有读取。" }
  if (
    /[0-9][。，,][0-9]/.test(text) ||
    q.length > 110 ||
    times.length > 1 ||
    parts.length > 1 ||
    dates.length > 1 ||
    lengths.length > 1
  )
    return clarification
  q = withoutBound.replace(
    /(?:只(?:看|查)(?:看|一下)?|(?:先别|别|不用|不要|先不)(?:帮我|替我)?(?:预约|约|安排|改动?|修改|订))$/,
    "",
  )
  if (/取消|提醒|通知|预约|发送|别查|不查|不要|先别|不用|帮我约|安排一下|改日历|挪动|添加|新建/.test(q))
    return readOnly
  const native = /(?:Mac|系统|本机|苹果)(?:的)?(?:系统)?日[历程]/i.test(q)
  if (native && (!explicit || !dates.length || /共享|示例|导出/.test(q))) return clarification
  const rest = q
    .replace(command, "")
    .replace(revise, "")
    .replace(date, "")
    .replace(period, "")
    .replace(
      /(?:mac|本机|系统|苹果)(?:的)?(?:系统)?日[历程]|(?:共享|示例|导出)?(?:日历|日程|行程|安排)/gi,
      "",
    )
    .replace(duration, "")
    .replace(
      /哪儿|哪里|哪些|哪个|什么时候|几点|有没有|还有没有|有空|是否|能不能|可以|腾出|空出|抽出|能放下|有|能|找出|找|空[档挡当]|空闲|空着|空余|连续|至少|一段|一个|时段|时间|的|里|吗|呢|吧|还有|够不够|我/g,
      "",
    )
  if (rest || (native && (q.match(/日[历程]/g) ?? []).length !== 1)) return clarification
  const inherit = !dates.length
  if (inherit && (!previous || !changing || prior.source === "mac" || /共享|示例|导出/.test(q)))
    return { error: "请明确说出哪天、哪个时段和日历。不会自动再读系统日历。" }
  const day = inherit ? prior.window.date.replace(/(\d+)-(\d+)-(\d+)/, "$1年$2月$3日") : dates[0]
  const part = parts[0] ?? (inherit ? prior.window.part : "全天")
  const requested = calendarRequest("查一下" + day + part + "的" + (native ? "Mac系统日历" : "共享日程"), now)
  if (!requested || requested.error) return requested ?? clarification
  if (inherit && requested.zone !== prior.window.zone) return clarification
  // A selected file grants a single day. A follow-up never silently switches
  // to the default shared JSON when the user changes the date.
  const copy = prior?.source === "ics" && !native && !/示例|共享|导出/.test(q)
  if (copy && (requested.date !== prior.window.date || requested.zone !== prior.window.zone))
    return { error: "这份日历副本只保留了上次所查当天的忙碌时段。请重新选文件再查。" }
  const minutes = lengths.length ? lengthOf(lengths[0]) : changing ? previous.minutes : NaN
  const lower = times.length
    ? offset(times[0], requested)
    : inherit && part === prior.window.part
      ? previous.lower
      : 0
  const start = Date.parse(requested.start),
    end = Date.parse(requested.end)
  if (
    !Number.isInteger(minutes) ||
    minutes < 1 ||
    minutes > 1440 ||
    !Number.isInteger(lower) ||
    lower < 0 ||
    lower * minute >= end - start
  )
    return clarification
  if (end <= now.getTime()) return { error: "这个时段已经过去了，请换一个时间。" }
  if (new Date(start).getTimezoneOffset() !== new Date(end - 1).getTimezoneOffset())
    return { error: "时段跨过本地时钟切换，请选一个不跨越切换点的时段。" }
  return {
    ...requested,
    availability: { minutes, lower },
    expectSource: inherit || copy ? prior.source : /示例/.test(q) ? "demo" : /导出/.test(q) ? "export" : undefined,
    ...(copy ? { source: "ics", busy: prior.window.busy } : {}),
  }
}

// A capability-bound read computes the gaps using a sweep over sorted busy
// intervals. No event details, dates or text of the request leave this host.
export const slotPrompt =
  "只调用一次 yunxi_read_record，核对符合时长的匿名空档。ranges 是按先后排列的起止分钟对。只返回一行 JSON，恰好三个整数键 count、start、end。count 取工具的 count。start 和 end 分别取第一对的第一个、第二个数字。ranges 为空时 start 和 end 都是 -1。"
export function availableRanges(snapshot, plan, at) {
  const { minutes, lower } = plan.availability
  const start = Date.parse(plan.start),
    end = Date.parse(plan.end)
  let cursor = Math.max(start + lower * minute, Math.ceil(at / minute) * minute)
  const ranges = []
  function gap(to) {
    if (to - cursor >= minutes * minute) ranges.push([(cursor - start) / minute, (to - start) / minute])
  }
  for (const row of snapshot.slots) {
    gap(row.from)
    cursor = Math.max(cursor, row.to)
  }
  gap(end)
  return ranges
}

export function coverageIssue(s, plan, at) {
  if (plan.availability?.exact && Date.parse(plan.start) < at)
    return "所选时间已开始，无法核对完整时段。没有预约。"
  if (Date.parse(plan.end) <= at) return "这个时段已经过去，没有预约。"
  if (plan.expectSource && plan.expectSource !== s.source)
    return "日程来源已经改变。这次没沿用之前的条件，请重新指定日期、来源和时长。"
  const reason = []
  if (s.truncated) reason.push("日程被截断")
  if (s.unavailable.length) reason.push(s.unavailable.join("、") + "没查到")
  if (s.allDay) reason.push("还有 " + s.allDay + " 项全天安排")
  return reason.length
    ? { demo: "示例日程", export: "共享日程", mac: "Mac 日历" }[s.source] +
        "，" +
        reason.join("，") +
        "，无法确认连续空档。没有预约。"
    : null
}
export function availabilityFact(snapshot, plan, at, value) {
  // Recompute from the whole snapshot, never from the two events saved
  // for a collision check. The Worker must have read the same projection.
  const ranges = availableRanges(snapshot, plan, at)
  const [start, end] = ranges[0] ?? [-1, -1]
  if (value.count !== ranges.length || value.start !== start || value.end !== end) return null
  const { start: lo, end: hi, date, part, zone } = plan
  return {
    kind: "agenda",
    source: snapshot.source,
    hash: snapshot.hash,
    window: { start: lo, end: hi, date, part, zone, ...(snapshot.source === "ics" ? { busy: plan.busy } : {}) },
    availability: {
      ...plan.availability,
      checkedAt: at,
      total: ranges.length,
      ranges: ranges.slice(0, 5),
      choice: 0,
    },
  }
}

export function validAvailability(f, from, until) {
  const a = f.availability
  if (!a) return false
  const keys = ["checkedAt", "choice", "lower", "minutes", "ranges", "total"]
  // Older receipts know the chosen interval but not the day the owner picked it.
  if (Object.hasOwn(a, "pickedAt")) keys.push("pickedAt")
  if (Object.hasOwn(a, "exact")) keys.push("exact")
  if (Object.keys(a).sort().join() !== keys.sort().join()) return false
  const { minutes, lower, checkedAt, total, ranges, choice } = a
  if (
    ![minutes, lower, checkedAt, total, choice].every(Number.isSafeInteger) ||
    minutes < 1 ||
    minutes > 1440 ||
    lower < 0 ||
    from + lower * minute >= until ||
    checkedAt <= 0 ||
    checkedAt >= until ||
    total < 0 ||
    total > 201 ||
    !Array.isArray(ranges) ||
    ranges.length !== Math.min(5, total) ||
    choice < 0 ||
    choice > ranges.length
  )
    return false
  let last = -1
  for (const pair of ranges) {
    if (!Array.isArray(pair) || pair.length !== 2 || !pair.every(Number.isSafeInteger)) return false
    const [lo, hi] = pair
    if (
      lo < lower ||
      lo <= last ||
      hi - lo < minutes ||
      from + lo * minute < checkedAt ||
      from + hi * minute > until
    )
      return false
    last = hi
  }
  if (Object.hasOwn(a, "pickedAt") && (!choice || !Number.isSafeInteger(a.pickedAt) ||
      a.pickedAt < checkedAt || a.pickedAt > from + ranges[choice - 1][0] * minute)) return false
  if (Object.hasOwn(a, "exact") && (a.exact !== true || !["export", "ics"].includes(f.source) ||
      choice || lower || total > 1 || from < checkedAt || until - from !== minutes * minute)) return false
  return true
}

export function outdated(f, at = Date.now()) {
  const a = f?.availability
  if (!a) return false
  const first = a.ranges[0]
  return (
    at < a.checkedAt ||
    at >= Date.parse(f.window.end) ||
    (a.exact && at > Date.parse(f.window.start)) ||
    (!!first && Date.parse(f.window.start) + first[0] * minute < at)
  )
}
function when(f, mins) {
  const t = Date.parse(f.window.start) + mins * minute
  const label = new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone: f.window.zone,
  }).format(t)
  return t === Date.parse(f.window.end) && label === "00:00" ? "24:00" : label
}
function range(f, n) {
  const [a, b] = f.availability.ranges[n - 1]
  return when(f, a) + "–" + when(f, b)
}
export function cutoff(f) {
  return f.availability.lower ? when(f, f.availability.lower) + " 起" : ""
}
export function checkedInterval(window, minutes) {
  return when({ window }, 0) + "–" + when({ window }, minutes)
}

export function availabilitySummary(f) {
  const a = f.availability,
    w = f.window
  const source = { demo: "示例日程", export: "共享日程", mac: "Mac 日历（只含已同步的可见日历）", ics: "所选 .ics 日历副本（只看此文件，未查实时日历或其他日历）" }[f.source]
  const lead = source + " · " + w.date + " " + w.part + " " + cutoff(f) + "（" + w.zone + "）"
  if (a.exact) {
    const interval = checkedInterval(w, a.minutes)
    let status = a.total ? "核对时整段仍然空闲" : "核对时已不再整段空闲"
    if (f.source === "ics" && !a.total) {
      // A new file need not be the same calendar. Give the evidence inside
      // this interval only, without attributing it to the previous source.
      const label = m => String(Math.floor(m / 60)).padStart(2, "0") + ":" + String(m % 60).padStart(2, "0")
      const [from, to] = w.busy[0]
      status += "。这份副本中" + (w.busy.length > 1 ? "第一段冲突在 " : "有安排的时段是 ") +
        label(from) + "–" + label(to)
    }
    return lead + "\n" + interval + "，" + status + "。没有预约，没改日历。"
  }
  const length = "连续 " + a.minutes + " 分钟"
  let body = "核对时没有符合" + length + "的空档。"
  if (a.total)
    body =
      "核对时可放下" +
      length +
      "的空档有 " +
      a.total +
      " 段" +
      (a.total > 5 ? "，先列前五段" : "") +
      "。\n" +
      a.ranges.map((_, i) => i + 1 + ". " + range(f, i + 1)).join("\n")
  if (a.choice) body += "\n已选第 " + a.choice + " 段 " + range(f, a.choice) + "。"
  return lead + "\n" + body + "\n没有预约，没改日历。"
}

// Accept only an explicit check of a chosen interval. Asking what time
// was chosen or requesting a booking must never open an attachment.
export function copyRecheck(text) {
  if (text.length > 180) return null
  const q = text.replace(/[，,。！？?! \t]/g, "")
  const check = /^(?:云熙)?(?:请|麻烦)?(用这份(?:日历|文件|副本))?(?:帮我|替我)?(重新核对|重新查|复查|再查|再核对|看看|查|核对)(?:一下)?(?:我)?(上次|刚才)?(?:我)?选(?:中|好|定)?的(?:那一?段|这段)?(?:时间段|时间|时段|空档)?((?:现在)?还(?:有空|空闲|空着|空|能用)(?:吗|么)?)?(?:先别约)?$/.exec(q)
  if (!check || !/段|时间|空档/.test(q) || (!check[4] && !/^(?:重新|复|再)/.test(check[2]))) return null
  return { file: Boolean(check[1]), latest: Boolean(check[3]) }
}

export function availabilityChoice(text) {
  const s = text.replace(/[\s，,。！!]/gu, "")
  const m =
    /^(?:就|那就|先)?(?:选|选中|选定)(?:第)?([一二三四五六七八九十两0-9]{1,2})(?:段|个)(?:空档|时间段|时间)?(?:吧|了)?(?:(?:先别|不要|先不|不用)(?:替我|帮我)?(?:约|预约|安排))?$/.exec(
      s,
    )
  return m ? num(m[1]) : null
}
export function availabilityFollowup(text, f) {
  const q = text.replace(/[\s，,。？?！!]/gu, ""),
    a = f.availability
  if (
    /^(?:我|我们)?(?:刚才|上次)?(?:我)?选(?:的|了|的是|定了)(?:哪一?段|几点|什么时间)(?:呢|来着)?$/.test(
      q,
    )
  )
    return a.choice
      ? "上次选的是 " + f.window.date + " " + range(f, a.choice) + "，没有预约。"
      : "这次还没选定时间，也没有预约。"
  if (/^(?:为什么|为啥).*(?:不行|不合适|不符合|不可以|没有了|没了)$/.test(q))
    return (
      "这次只保留" + (cutoff(f) || "指定时段内") + "能连续空出 " + a.minutes + " 分钟的整段时间，不能拼接。"
    )
  if (/^(?:那|刚才|上次)?(?:的)?(?:空档|空闲时间|候选时间)(?:有哪些|呢|是什么|是几点)?$/.test(q))
    return availabilitySummary(f)
  return null
}

export function chosenInterval(f) {
  const a = f?.availability
  if (!a?.choice) return null
  const [lo, hi] = a.ranges[a.choice - 1]
  const origin = Date.parse(f.window.start)
  return {
    start: origin + lo * minute,
    end: origin + hi * minute,
    label: range(f, a.choice),
    minutes: hi - lo,
  }
}

// Re-read only the previously chosen interval. A prior Mac grant is never
// reusable, and a demo must not masquerade as someone's actual schedule.
export function recheckInterval(f, now) {
  if (f.source === "ics")
    return { text: "上次只查了所选日历副本。请重新选择更新的 .ics 文件，点「复查上次选择」后发送。没有预约。" }
  if (!f.availability?.choice || f.source !== "export")
    return { text: "只有共享日程导出里的选择可以这样复查。没有读取系统日历，也没有预约。" }
  return exactInterval(f, now)
}

// Only the endpoints and their original calendar day may be reused. Never
// carry previous busy minutes or the old source hash into a new file check.
export function exactInterval(f, now) {
  const slot = chosenInterval(f)
  if (!slot || now > slot.start) return { text: "所选时段已过或已开始，没有重新核对或预约。" }
  if (now < (f.availability.pickedAt ?? f.availability.checkedAt) ||
      f.window.zone !== Intl.DateTimeFormat().resolvedOptions().timeZone)
    return { text: "本机时间或时区已变化，请重新指定日期和时段。没有预约。" }
  return {
    recheck: {
      date: f.window.date, zone: f.window.zone, part: f.window.part,
      start: new Date(slot.start).toISOString(), end: new Date(slot.end).toISOString(),
      source: "shared", expectSource: f.source, availability: { minutes: slot.minutes, lower: 0, exact: true },
    },
  }
}

// A long free window is not a proposal to use the entire window. Take
// exactly the requested duration from the start of the chosen interval.
export function selectedSlot(f) {
  const a = f?.availability
  const slot = chosenInterval(f)
  const now = Date.now()
  if (!slot || f.source !== "export" || now < (a.pickedAt ?? a.checkedAt) || now > slot.start) return null
  const [start, end] = a.ranges[a.choice-1]
  if (end-start < a.minutes || Intl.DateTimeFormat().resolvedOptions().timeZone !== f.window.zone) return null
  return f.window.date + " " + when(f,start) + "–" + when(f,start+a.minutes) + "（" + f.window.zone + "）"
}
