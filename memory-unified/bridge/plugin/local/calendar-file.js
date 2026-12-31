// Only busy minutes cross this interface. No attachments or calendar properties leave the reader.
const limit = 256 * 1024
const minute = 60_000
const day = 1440 * minute
const components = {
  VCALENDAR: ["VEVENT", "VTIMEZONE"],
  VEVENT: ["VALARM"],
  VTIMEZONE: ["STANDARD", "DAYLIGHT"],
}
const invalid = "这个日历文件格式无效，无法确认忙段。"
const unsupported = "这个日历含有无法核对的日程规则，无法确认忙段。"
const clock = "这天的本地时钟有变化，或日程时区无法确认。"

class CalendarFileError extends Error {
  name = "CalendarFileError"
}
function fail(message = invalid) {
  throw new CalendarFileError(message)
}

function decode(attachment) {
  if (!attachment || typeof attachment !== "object" ||
      Reflect.ownKeys(attachment).length !== 2 ||
      !Object.hasOwn(attachment, "name") || !Object.hasOwn(attachment, "base64")) fail()
  const { name, base64 } = attachment
  if (typeof name !== "string" || name.length <= 4 || !/\.ics$/i.test(name) ||
      /[\\/:\p{Cc}\p{Cf}\p{Cs}]/u.test(name)) fail("请提供有效的 .ics 日历附件。")
  if (typeof base64 !== "string" || base64.length > Math.ceil(limit / 3) * 4)
    fail("日历附件大小超过限制，或附件格式无效。")
  const bytes = Buffer.from(base64, "base64")
  if (!bytes.length || bytes.length > limit || bytes.toString("base64") !== base64) fail()
  // A folded line may split a UTF-8 character between two physical lines.
  const unfolded = Buffer.from(bytes.toString("latin1").replace(/\r?\n[ \t]/g, ""), "latin1")
  const contents = new TextDecoder("utf-8", { fatal: true }).decode(unfolded)
  if (/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)/.test(contents)) fail()
  const lines = contents.split(/\r?\n/)
  if (lines.at(-1) === "") lines.pop()
  return lines
}

// A colon inside a quoted parameter is data, and a comma can delimit several values.
function contentLine(line) {
  const token = /^[a-z0-9-]+/i.exec(line)?.[0]
  if (!token) fail()
  const params = new Map()
  const keyPattern = /;([a-z0-9-]+)=/iy
  const valuePattern = /"[^"]*"|[^":;,]+/y
  let pos = token.length
  while (line[pos] === ";") {
    keyPattern.lastIndex = pos
    const name = keyPattern.exec(line)?.[1].toUpperCase()
    if (!name || params.has(name)) fail()
    pos = keyPattern.lastIndex
    const values = []
    for (;;) {
      valuePattern.lastIndex = pos
      const value = valuePattern.exec(line)?.[0]
      if (value === undefined) fail()
      values.push(value.startsWith('"') ? value.slice(1, -1) : value)
      pos = valuePattern.lastIndex
      if (line[pos] !== ",") break
      pos++
    }
    params.set(name, values)
  }
  if (line[pos] !== ":") fail()
  return [token.toUpperCase(), { value: line.slice(pos + 1), params }]
}

function calendar(lines) {
  let root
  const stack = []
  for (const line of lines) {
    const [key, property] = contentLine(line)
    const parent = stack.at(-1)
    if (key === "BEGIN" || key === "END") {
      const name = property.value.toUpperCase()
      if (property.params.size) fail()
      if (key === "END") {
        if (parent?.name !== name) fail()
        stack.pop()
        continue
      }
      const component = { name, children: [], properties: new Map() }
      if (parent) {
        if (!Object.hasOwn(components, parent.name) || !components[parent.name].includes(name)) fail(unsupported)
        parent.children.push(component)
      } else {
        if (root || name !== "VCALENDAR") fail()
        root = component
      }
      stack.push(component)
    } else {
      if (!parent) fail()
      const prior = parent.properties.get(key) ?? []
      prior.push(property)
      parent.properties.set(key, prior)
    }
  }
  if (!root || stack.length) fail()
  return root
}

function single(component, name) {
  const properties = component.properties.get(name)
  if (properties?.length > 1) fail()
  return properties?.[0]
}

function plain(component, name) {
  const property = single(component, name)
  if (property?.params.size) fail()
  return property?.value
}

function timeZone(zone) {
  if (typeof zone !== "string" || !/^[a-z][a-z0-9_+\/-]*$/i.test(zone)) fail(clock)
  try {
    return new Intl.DateTimeFormat("en-GB-u-ca-iso8601-nu-latn", {
      timeZone: zone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23",
    })
  } catch {
    fail(clock)
  }
}

function wallMillis(value, allDay) {
  const m = /^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2}))?$/.exec(value)
  if (!m || Boolean(m[4]) === allDay || m[1] === "0000") fail()
  const iso = m[1] + "-" + m[2] + "-" + m[3] + "T" + (allDay ? "00:00:00" : m[4] + ":" + m[5] + ":" + m[6])
  const date = new Date(iso + "Z")
  if (!Number.isFinite(+date) || date.toISOString().slice(0, 19) !== iso) fail()
  return +date
}

function localClock(zone) {
  const formatter = timeZone(zone)
  const zoneName = formatter.resolvedOptions().timeZone
  const offset = (instant) => {
    const parts = Object.fromEntries(formatter.formatToParts(instant).map(({ type, value }) => [type, value]))
    return wallMillis(parts.year.padStart(4, "0") + parts.month + parts.day + "T" +
      parts.hour + parts.minute + parts.second, false) - instant
  }
  const cache = new Map()
  function instant(wall) {
    const civilDay = Math.floor(wall / day) * day
    if (!cache.has(civilDay)) {
      cache.set(civilDay, [...new Set([-1, 0, 1, 2].map((n) => offset(civilDay + n * day)))])
    }
    const matches = cache.get(civilDay).map((n) => wall - n).filter((n) => n + offset(n) === wall)
    if (matches.length !== 1) fail(clock)
    return matches[0]
  }
  return { zoneName, offset, instant }
}

function eventTime(property, convert) {
  if (!property || [...property.params.keys()].some((key) => key !== "VALUE" && key !== "TZID")) fail()
  const type = property.params.get("VALUE") ?? ["DATE-TIME"]
  const zone = property.params.get("TZID")
  if (type.length !== 1 || (zone && zone.length !== 1)) fail()
  const allDay = type[0].toUpperCase() === "DATE"
  const utc = property.value.endsWith("Z")
  if (allDay ? zone || utc : type[0].toUpperCase() !== "DATE-TIME" || (zone && utc)) fail()
  const wall = wallMillis(utc ? property.value.slice(0, -1) : property.value, allDay)
  return { allDay, instant: allDay || utc ? wall : convert(wall, zone?.[0]) }
}

function fixedDuration(value) {
  const parts = /^\+?PT(?:(\d+)H)?(?:(\d+)M)?$/.exec(value)
  if (!parts) fail(unsupported)
  const minutes = Number(parts[1] ?? 0) * 60 + Number(parts[2] ?? 0)
  if (!Number.isSafeInteger(minutes * minute) || minutes <= 0) fail(unsupported)
  return minutes * minute
}

function checkTimezone(component, seen) {
  const id = plain(component, "TZID")
  if (!id || seen.has(id) || !component.children.length) fail()
  seen.add(id)
  for (const child of component.children) {
    wallMillis(plain(child, "DTSTART"), false)
    for (const name of ["TZOFFSETFROM", "TZOFFSETTO"]) {
      if (!/^[+-](?:[01]\d|2[0-3])[0-5]\d(?:[0-5]\d)?$/.test(plain(child, name) ?? "")) fail()
    }
  }
}

function eventInterval(component, convert, seen) {
  const recurrence = ["RRULE", "RDATE", "EXDATE", "EXRULE", "RECURRENCE-ID"]
  if (recurrence.some((name) => component.properties.has(name))) fail(unsupported)
  const uid = single(component, "UID")?.value
  if (uid !== undefined) {
    if (!uid || seen.has(uid)) fail(unsupported)
    seen.add(uid)
  }
  for (const alarm of component.children) {
    if (!["AUDIO", "DISPLAY", "EMAIL"].includes(plain(alarm, "ACTION")?.toUpperCase()) ||
        !single(alarm, "TRIGGER")?.value) fail()
  }
  const status = plain(component, "STATUS")?.toUpperCase() ?? "CONFIRMED"
  const trans = plain(component, "TRANSP")?.toUpperCase() ?? "OPAQUE"
  if (!["CONFIRMED", "TENTATIVE", "CANCELLED"].includes(status) ||
      !["OPAQUE", "TRANSPARENT"].includes(trans)) fail(unsupported)
  const start = eventTime(single(component, "DTSTART"), convert)
  const endProperty = single(component, "DTEND")
  const duration = plain(component, "DURATION")
  if (duration !== undefined && (endProperty || start.allDay)) fail(unsupported)
  let end
  if (endProperty) {
    end = eventTime(endProperty, convert)
    if (start.allDay !== end.allDay) fail()
  } else if (duration !== undefined || start.allDay) {
    end = { instant: start.instant + (start.allDay ? day : fixedDuration(duration)) }
    if (!Number.isFinite(+new Date(end.instant))) fail()
  } else {
    fail(unsupported)
  }
  if (end.instant <= start.instant) fail()
  return { start: start.instant, end: end.instant, allDay: start.allDay, busy: status !== "CANCELLED" && trans !== "TRANSPARENT" }
}

// A reopened receipt must use the recorded time zone even after travel.
export function calendarDay(date, zone) {
  if (typeof date !== "string" || date.length !== 10 || !/^\d{4}-\d{2}-\d{2}$/.test(date)) fail()
  const civil = wallMillis(date.replaceAll("-", ""), true)
  const local = localClock(zone)
  const midnight = local.instant(civil)
  const nextMidnight = local.instant(civil + day)
  if (nextMidnight - midnight !== day) fail(clock)
  const dayOffset = local.offset(midnight)
  for (let hour = 1; hour < 24; hour++) {
    if (local.offset(midnight + hour * 60 * minute) !== dayOffset) fail(clock)
  }
  return { civil, midnight, local }
}

function readDay(attachment, date, zone) {
  const root = calendar(decode(attachment))
  if (plain(root, "VERSION") !== "2.0") fail()
  const method = plain(root, "METHOD")
  if (method !== undefined && method.toUpperCase() !== "PUBLISH") fail(unsupported)
  const { civil, midnight, local } = calendarDay(date, zone)
  const zones = new Map()
  function convert(wall, name) {
    if (name === undefined) return local.instant(wall)
    if (!zones.has(name)) zones.set(name, timeZone(name).resolvedOptions().timeZone)
    const eventZone = zones.get(name)
    if (eventZone === "UTC") return wall
    if (eventZone !== local.zoneName) fail(clock)
    return local.instant(wall)
  }
  const ranges = []
  const seenZones = new Set()
  const seenEvents = new Set()
  let covered = false
  for (const component of root.children) {
    if (component.name === "VTIMEZONE") {
      // Known IANA identifiers use the system rules. File-defined rules never change the local clock.
      checkTimezone(component, seenZones)
      continue
    }
    const interval = eventInterval(component, convert, seenEvents)
    const base = interval.allDay ? civil : midnight
    const start = Math.max(interval.start - base, 0)
    const end = Math.min(interval.end - base, day)
    if (end <= start) continue
    covered = true
    if (interval.busy) ranges.push([Math.floor(start / minute), Math.ceil(end / minute)])
  }
  if (!covered) fail("这个日历没有覆盖所选日期的日程，无法确认空档。")
  const merged = []
  for (const [start, end] of ranges.sort((a, b) => a[0] - b[0])) {
    const previous = merged.at(-1)
    if (previous && start <= previous[1]) previous[1] = Math.max(previous[1], end)
    else merged.push([start, end])
  }
  if (merged.length > 200) fail("这个日历的忙段过多，无法确认空档。")
  return merged
}

export function readCalendarFile(attachment, options) {
  try {
    const { date, zone } = options
    return readDay(attachment, date, zone)
  } catch (error) {
    if (error instanceof CalendarFileError) throw error
    fail()
  }
}
