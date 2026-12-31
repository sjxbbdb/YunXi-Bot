import { parseNumber } from "./work-source.js"

// Resolve calendar days once, at the user's turn. Instants are persisted with their original local zone.
const pad = (n) => String(n).padStart(2, "0")
export const localDate = (d) => d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate())
export const wallTime = (d) => pad(d.getHours()) + ":" + pad(d.getMinutes())
const zone = () => Intl.DateTimeFormat().resolvedOptions().timeZone
const clean = (text) => text.replace(/\s+/gu, "").replace(/[。？?！!，,~～]+$/u, "")
const dayName = (d) =>
  d.getFullYear() + "年" + (d.getMonth() + 1) + "月" + d.getDate() + "日，星期" + "日一二三四五六"[d.getDay()]
const dayShift = { 前天: -2, 昨天: -1, 今天: 0, 今日: 0, 明天: 1, 明日: 1, 后天: 2 }
const dayAt = (now, shift) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + shift, 12)
const stamp = (d) => d.toISOString().replace(".000Z", "Z")
export function answerClock(text, now = new Date()) {
  const q = clean(text).replace(/^(?:云熙[，,]?)?(?:告诉我|你知道)?/, "")
  const m =
    /^(昨天|今天|今日|明天|明日|后天|前天|现在)?(?:是)?(?:几月几[号日]|几号|几日|星期几|周几|礼拜几|什么日期|哪一天|日期)(?:了|呀|啊|呢|吗)?$/.exec(
      q,
    )
  if (m) return dayName(dayAt(now, dayShift[m[1]] ?? 0)) + "。"
  if (/^(?:现在|本地|这会儿)?(?:是)?(?:几点(?:钟)?(?:了)?|什么时间|什么时间了)(?:呀|呢|啊|吗)?$/.test(q))
    return "现在是 " + wallTime(now) + "，" + dayName(now) + "。"
  if (/^(?:今天|明天|现在)?(?:是)?(?:圣诞节?|圣诞节?吗|圣诞节?了?吗)$/.test(q) && q.endsWith("吗")) {
    const d = dayAt(now, q.startsWith("明天") ? 1 : 0)
    return (
      dayName(d) + (d.getMonth() === 11 && d.getDate() === 25 ? "，是圣诞节。" : "，圣诞节是 12 月 25 日。")
    )
  }
  return null
}
const periods = {
  全天: [0, 24],
  凌晨: [0, 6],
  早上: [6, 12],
  上午: [6, 12],
  中午: [12, 14],
  下午: [12, 18],
  晚上: [18, 24],
}
function localInstant(d, h, m = 0) {
  const t = new Date(d.getFullYear(), d.getMonth(), d.getDate() + (h === 24 ? 1 : 0), h % 24, m)
  const exact = (x) =>
    localDate(x) === localDate(h === 24 ? dayAt(d, 1) : d) && x.getHours() === h % 24 && x.getMinutes() === m
  if (!exact(t)) return null
  // A repeated wall time across an offset change has two possible instants. Do not pick one implicitly.
  for (const k of [-1, 1]) {
    const delta = dayAt(t, k).getTimezoneOffset() - t.getTimezoneOffset()
    if (delta && exact(new Date(t.getTime() + delta * 60000))) return null
  }
  return t
}
const calendarWords =
  /日程|日历|安排|行程|会议|有会吗|有空吗|有冲突|撞车|时间冲突|忙不忙|有啥会|有啥事|有什么事/
const polite =
  /^(?:云熙[，,]?)?(?:麻烦|请)?(?:你)?(?:帮我|给我|替我|帮忙)?(?:看一下|看看|查看|查一下|查查|查|核对一下|核对|看|读一下|查询|说说|告诉我)/
const relative =
  /前天|昨天|今天|今日|明天|明日|后天|明早|明晚|今晚|今早|昨晚|昨早|后天早上|\d{4}年\d{1,2}月\d{1,2}[日号]|\d{1,2}月\d{1,2}[日号]/g
const ranges = /早上|上午|下午|晚上|中午|凌晨|全天/g
function compactDay(s) {
  return s.replace(/([今明昨])([早晚])/g, (_, a, b) => a + "天" + (b === "早" ? "早上" : "晚上"))
}
// A date, the word "会议" and a question mark can also be a private
// story. Only a complete calendar question implies permission to read.
function calendarQuestion(q) {
  const tail = q.replace(relative, "").replace(ranges, "")
    .replace(/^(?:我)?(?:的)?(?:示例|共享)?/, "").replace(/[呢吗呀啊]$/, "")
  if (/^(?:有空|有会|有啥会|有啥事|有什么事|忙不忙|有没有会|几点有会)$/.test(tail)) return true
  if (/^(?:还)?(?:有|有没有|有哪些|有多少|有几个|有几场|有什么|有啥|几场|几个|几点有)(?:会议|日程|日历|安排|行程)$/.test(tail)) return true
  const ask = tail.replace(/^(?:会议|日程|日历|安排|行程)(?:之间|里|上)?/, "")
  if (ask !== tail && /^(?:有哪些|有什么|有啥|有几场|有多少|有几个|几点开始|几点结束|有没有安排|有哪些安排|有什么安排)$/.test(ask)) return true
  return /^(?:会不会|有没有|有没|有|会|是否|是否有)?(?:时间)?(?:冲突|撞车|重叠)(?:了)?$/.test(ask)
}
export function calendarRequest(text, now = new Date()) {
  const q = compactDay(clean(text))
  if (!calendarWords.test(q) || /^(?:请)?(?:你)?(?:不用|先别|别|不要|暂停|上次|之前)|[「“"'『]/.test(q))
    return null
  // A repeat is a new read, with its own request ID. Match only an explicit
  // shared-calendar question. Never infer permission for a personal calendar.
  const again = /^(?:云熙[，,]?)?(?:麻烦|请)?你?(?:再(?:帮我|替我|给我)?|(?:帮我|替我|给我)再)(?:查看|查一下|看看|看一下|查查|查询|核对一下|核对|查|看)/.exec(q)
  if (again) {
    const subject = q.slice(again[0].length).replace(relative, "").replace(ranges, "")
    if (!/^的?(?:共享|示例)?(?:安排|日程|日历|行程|会议)(?:有没有冲突|有冲突吗|有没有撞车|会不会撞车|有没有重叠|有哪些安排)?(?:呢|吧)?$/.test(subject))
      return { error: "请单独说要复查哪天的共享日程。这次没有查询。" }
  }
  if (!polite.test(q) && /你有空|你忙不忙|陪我|陪你|想你|想我|你.*安排/.test(q)) return null
  const ask =
    !!again ||
    polite.test(q) ||
    (/^(?:我)?(?:昨|今|明|后|前天|\d+月|\d{4}年)/.test(q) &&
      /(?:吗|呢|什么|几[点个场]|冲突|撞车|忙不忙|有没|有啥|有哪些|多少)/.test(q))
  if (ask && !again && !polite.test(q) && !calendarQuestion(q) &&
      !/(?:mac|系统|苹果|本机)(?:的)?(?:系统)?(?:日历|日程)|[0-9一二三四五六七八九十两][时点]/i.test(q)) return null
  const edit = /改|取消|调[整到]|挪|删除|推迟|提前|新建|添加|订个|帮我约|帮我安排|改成|发给|提醒我|通知/.test(
    q.replace(/(?:不要|先别|别|不许|不用)(?:改动?|取消|调整|删除|修改)/g, ""),
  )
  if (edit && (ask || /^(?:请|麻烦)?(?:你)?(?:帮我|给我|替我|把|改|取消|删除)/.test(q)))
    return { error: "这次涉及修改、通知或提醒，我没有执行。可以先单独问我哪天的日程有冲突。" }
  if (!ask) return null
  if (
    /(?:不要|先别|别|不许|不用|禁止|无需)(?:再|帮我)?(?:看|查|读|访问|用|打开|碰|核对)|算了|停下|取消查询/.test(
      q,
    )
  )
    return { error: "这次我没有查日历。" }
  const days = [...q.matchAll(relative)].map((m) => m[0])
  const parts = q.match(ranges) ?? []
  if (
    days.length !== 1 ||
    parts.length > 1 ||
    /大后天|大前天|[0-9一二三四五六七八九十两]时(?!间)|[点时][半钟分]|\d[:：]\d|[0-9一二三四五六七八九十两]点|小时|时区|时间的|当地时间|本周|下周|周[一二三四五六日天]|(?:UTC|GMT|PST|EST)/i.test(
      q,
    )
  )
    return { error: "这次要查哪一天、哪个时段？可以说「明天上午的日程」。我按这台 Mac 的当地时间查。" }
  const token = days[0]
  let day
  if (Object.hasOwn(dayShift, token)) day = dayAt(now, dayShift[token])
  else {
    const [, y, month, date] = /^(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]$/.exec(token)
    const year = y ? Number(y) : now.getFullYear()
    day = new Date(year, Number(month) - 1, Number(date), 12)
    if (day.getFullYear() !== year || day.getMonth() + 1 !== Number(month) || day.getDate() !== Number(date))
      return { error: "这个日期不存在，请核对一下年月日。" }
  }
  const part = parts[0] ?? "全天"
  const [a, b] = periods[part],
    start = localInstant(day, a),
    end = localInstant(day, b)
  if (!start || !end || !(end > start)) return { error: "这天的本地时钟有变化，查询时段不明确。" }
  const system = /(?:mac|系统|苹果|本机)(?:的)?(?:系统)?(?:日历|日程)/i.test(q)
  if ((system && /示例|共享|导出/.test(q)) || (!system && /我的|个人日历|真实|本机|mac|苹果|系统/i.test(q)))
    return { error: "请指定要查共享日程还是 Mac 系统日历。这次两边都没查。" }
  if (system) {
    // A personal read requires a single, explicit request. Do not infer consent from a passing mention.
    const target = q.replace(polite, "").replace(relative, "").replace(ranges, "")
    if (
      !polite.test(q) ||
      !/^的?(?:mac|系统|苹果|本机)(?:的)?(?:系统)?(?:日历|日程)(?:的)?(?:有没有冲突|有冲突吗|有没有撞车|有没有安排|有哪些安排)?$/i.test(
        target,
      )
    )
      return { error: "这次没读系统日历。可以单独说「查一下明天上午的 Mac 系统日历」。" }
  }
  return {
    start: stamp(start),
    end: stamp(end),
    date: localDate(day),
    zone: zone(),
    part,
    source: system ? "mac" : "shared",
  }
}

const digits = "零一二三四五六七八九"
function number(str) {
  if (!str) return 0
  if (/^\d{1,2}$/.test(str)) return Number(str)
  if (str === "半") return 30
  str = str.replace("两", "二")
  if (str.length === 1 && digits.includes(str)) return digits.indexOf(str)
  const parts = /^([一二三四五]?)十([一二三四五六七八九]?)$/.exec(str)
  return parts
    ? (parts[1] ? digits.indexOf(parts[1]) : 1) * 10 + (parts[2] ? digits.indexOf(parts[2]) : 0)
    : NaN
}
// Stored labels carry the original date and zone to the minute. Preserve the
// seconds of relative appointments on screen even if the Mac changes zones.
export function reminderLabel({ at, label }) {
  return at % 60000 ? label + ":" + pad(Math.floor(at / 1000) % 60) : label
}
// A duration is elapsed time. A wall-clock appointment still goes through
// localInstant, which rejects skipped and ambiguous local clock readings.
function durationMs(text) {
  if (text === "半小时" || text === "半个小时") return 1800000
  const d = /^([0-9]{1,4}|[一二三四五六七八九十两]{1,3})(分钟|个?小时)$/.exec(text)
  if (!d) return null
  const n = parseNumber(d[1])
  const minutes = d[2] === "分钟" ? n : n * 60
  return minutes > 0 && minutes <= 48 * 60 ? minutes * 60000 : null
}
export function reminderTime(text, now = new Date(), previousAt) {
  const q = compactDay(clean(text)).replace(/^云熙[，,]?/, "")
  // The number refers to the visible edition, never an original line or
  // a time. Reuse wall-clock and elapsed-time handling without accepting
  // quoted instructions, a reschedule or a second action as an item order.
  const item = /^(.{1,36}?)[，,]?提醒我(?:再|去)?(?:跟进|跟一下|核对|检查)(?:一下)?(?:这份|这版|刚才那份)?(?:会议)?(?:待办清单|清单|待办)?(?:里|中)?的?第([一二三四五六七八九十两0-9]{1,4})[条项](?:待办|事项)?(?:吧)?$/.exec(q)
  if (!item) return appointmentTime(q, now, previousAt)
  const n = parseNumber(item[2])
  const time = appointmentTime(item[1] + "提醒我", now, previousAt)
  if (!time?.at || time.change || !n || /[?？\r\n]|别|不要/.test(text))
    return { error: "没有设置提醒。请说清时间和清单序号，例如「十分钟后提醒我跟进清单第二条」。" }
  return { ...time, sheetItem: n }
}
function appointmentTime(q, now, previousAt) {
  const move = /^(?:请|帮我)?(?:把|将)?(?:刚才的|之前的|那条|这个|这条|原来的)?(?:结果)?提醒(?:时间)?(改到|改成|改为|挪到|推迟|延后)(.+)$/.exec(q)
  const change = !!move || /^(?:请|那就)?(?:改到|改成|改为|挪到).+提醒我/.test(q)
  const bad = { error: "没能确认提醒时间。可以说「十分钟后提醒我」或「把提醒改到明早九点」。" }
  const appointment = (d) => ({
    at: d.getTime(), zone: zone(), label: localDate(d) + " " + wallTime(d), ...(change ? { change } : {}),
  })
  if (move) {
    const target = move[2].replace(/吧$/, "")
    if (move[1] === "推迟" || move[1] === "延后") {
      const offset = durationMs(target)
      if (!offset || !Number.isSafeInteger(previousAt)) return bad
      const d = new Date(previousAt + offset)
      return d > now ? appointment(d) : bad
    }
    q = /提醒我/.test(target) ? target : target + "提醒我"
  } else if (change) q = q.replace(/^(?:请|那就)?(?:改到|改成|改为|挪到)/, "")
  const rel = /^(?:(?:今天|现在)?(?:先)?(?:别|不要)(?:提工作|说工作|说结果|打扰我)了?[，,。])?(?:那|请|就)?((?:再)?过)?([0-9零一二三四五六七八九十百两半]+(?:分钟|个?小时))(后)?(?:再)?提醒我(?:一下|这件事|这件事吧|这事|看结果|看日程)?$/.exec(q)
  if (rel) {
    if (!rel[1] && !rel[3]) return bad
    const offset = durationMs(rel[2])
    return offset ? appointment(new Date(now.getTime() + offset)) : bad
  }
  if (/^(?:请|再|那|过|再过)?[0-9零一二三四五六七八九十百两半.]+(?:秒钟?|分钟?|个?小时)后?.*提醒我/.test(q))
    return bad
  const match =
    /^(?:(?:今天|现在)?(?:先)?(?:别|不要)(?:提工作|说工作|说结果|打扰我)了?[，,。])?(?:那|请|就)?(今天|明天|后天)(凌晨|上午|早上|下午|中午|晚上)?([0-9零一二三四五六七八九十两]{1,3})([点:：])([0-9零一二三四五六七八九十两半]{0,3})分?(?:再)?提醒我(?:一下|这件事|这件事吧|这事|看结果|看日程)?$/.exec(
      q,
    )
  if (!match) return change ? bad : null
  const [, when, part, h, sep, m] = match
  const error = { error: "时间不够明确或已经过了。可以说「明早八点半提醒我」，我按本机时间记。" }
  let hour = number(h)
  const minute = number(/^零[一二三四五六七八九]$/.test(m) ? m.slice(1) : m)
  if ((sep !== "点" && !/^\d{2}$/.test(m)) || !(hour >= 0 && hour < 24 && minute >= 0 && minute < 60))
    return error
  if (!part && hour < 13 && sep === "点") return error
  if (["下午", "中午", "晚上"].includes(part) && hour >= 1 && hour < 12) hour += 12
  if (part === "凌晨" && hour === 12) hour = 0
  if (part && (hour < periods[part][0] || hour >= periods[part][1])) return error
  const d = localInstant(dayAt(now, dayShift[when]), hour, minute)
  if (!d || !(d > now)) return error
  return appointment(d)
}
