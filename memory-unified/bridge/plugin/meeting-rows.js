// A row preserves its physical source line so the caller can verify it against the minutes.
const actionHeading =
  /^(?:待办(?:事项|清单|项)?|行动(?:事项|项|清单|计划)|任务清单|跟进(?:事项|清单|项)|后续(?:安排|行动|事项)|下一步(?:行动|安排)?|未完成事项|已完成事项|已取消事项)$/u
const otherHeading =
  /^(?:会议(?:纪要|记录|议题|议程|结论|信息|内容)|讨论(?:事项|要点|内容)?|背景|重点|要点|摘要|风险(?:和问题|项)?|决定|结论|决议|已定事项|备注|说明|附录)$/u
const listMark = /^(?:[-+*•]\s+|\d{1,4}[.)、．）]\s*)/u
const checkbox = /^(?:\[([ xX✓✔√])\]|([☐☑☒]))\s*/u
const actionLabel = /^(?:行动项|待办(?:事项|项)?|任务|跟进事项|事项)\s*[:：]\s*/u
const noTask =
  /^(?:(?:暂无|没有|无)(?:其他|新增|新)?(?:待办|任务|行动项|事项)?|无新增|不适用|待定|待确认|[—–-]+|N\/A)[。.!！]?$/iu
const contextLine =
  /^(?:备注|注释|说明|提示|示例|背景|议题|参会人|主持人|记录人|会议日期|会议时间|抄送|风险|决议|结论|进展)\s*[:：]/u
const actionVerb =
  /^(?:请|须|需(?:要)?|务必|复核|核查|核对|确认|检查|验收|评审|校对|补充|补齐|补发|补测|补录|更新|修订|调整|修改|重做|整理|汇总|撰写|准备|完成|提交|审核|审批|发送|发布|通知|对接|联系|跟进|答复|回复|提报|申请|采购|安排|预约|部署|交付|寄送|发货|统计|排查|修复|测试|调试|复测|清点|收集|核实|落实|提供|制定|输出|制作|同步|打印|上传|归档|登记|清理|录入|恢复|重启|取消)/u

const ownerLabel = "负责人(?:/责任人)?|责任人|经办人|跟进人|Owner"
const dueLabel =
  "截止(?:日期|时间|日)?|截至|交付(?:日期|时间)|完成(?:日期|时间|期限)|最晚完成时间|到期(?:日|日期)?|期限|DDL|Due(?: Date)?"
const statusLabel = "状态|进度|Status"
const noteLabel = "备注|说明|注释"
const fieldLabels = [ownerLabel, dueLabel, statusLabel, noteLabel]
const fields = fieldLabels.map((part) => new RegExp(`^(?:${part})\\s*[:：]\\s*`, "iu"))
const fieldLead = `(?:${fieldLabels.join("|")})\\s*[:：]`
const fieldBoundary = new RegExp(`(?:[，,；;|｜。（(]\\s*|(?<!\\s)\\s+)(?=${fieldLead})`, "giu")
const fullDate =
  "\\d{4}(?:年\\s*\\d{1,2}月\\s*\\d{1,2}[日号]|-\\d{1,2}-\\d{1,2}|/\\d{1,2}/\\d{1,2}|\\.\\d{1,2}\\.\\d{1,2})"
const monthDay = "\\d{1,2}月\\s*\\d{1,2}[日号]"
const date = `(?:${fullDate}|${monthDay})`
const vagueDate =
  "(?:今天|明天|后天|大后天|明早|今晚|当日|次日|本周(?:[一二三四五六日天末])?|下周(?:[一二三四五六日天末])?|下下周(?:[一二三四五六日天末])?|周[一二三四五六日天末]|月底|下月(?:底|初)|月末|年底|下班|[0-9一二三四五六七八九十]{1,3}[日号])"
const dueValue = new RegExp(
  `^(${date})(?:[ T](?:[01]?\\d|2[0-3])[:：][0-5]\\d)?(?:\\s*(?:之?前|截止))?[。.!！]?$`,
  "u",
)
const relative = new RegExp(`^(?:最晚|于|在)?\\s*${vagueDate}(?:之?前|截止)`, "u")
const beforeDate = new RegExp(`^(?:最晚|于|在)?\\s*(${date})\\s*(?:之?前|截止)`, "u")
// A name in prose must be attached to an assignment or a deadline clause.
const barePerson = "[\\p{Script=Han}]{2,4}?|[A-Za-z][A-Za-z0-9_.-]{1,23}?"
const assigned = new RegExp(`^(?:请\\s*)?(?:由\\s*)?(${barePerson})\\s*(?:来负责|负责)`, "u")
const assignedDue = new RegExp(
  `^(?:请\\s*)?(?:由\\s*)?(${barePerson})\\s*(?:(?:于|在)\\s*)?(?=(?:${date}|${vagueDate})\\s*(?:之?前|截止))`,
  "u",
)
const dueClause = new RegExp(
  `(?:[,，;；（(]\\s*|(?<!\\s)\\s+)(?:(?:最晚|请于|于|在)\\s*)?(${date})\\s*(?:之?前|截止)\\s*[）)]?[。.!！]?$`,
  "u",
)
const peopleUnknown =
  /^(?:暂无|暂未(?:指派|确定)?|暂无人|未(?:定|分配|明确|知)|待(?:定|确认|分配)|待指派|不详|无人|无|待补|各位|大家|所有人|有空的人|相关人员|视情况|TBD|TBC|[-—–]+|N\/A)(?:$|[、 /／:：。，,!?！？])/iu
const deictic =
  /^(?:我|你|您|他|她|他们|她们|它们|我们|你们|双方|对应人|相关同事|会议决定|会上决定|会议要求|会上要求|正在|继续|目前|调整|由谁|谁来|有人|不再|暂不|本周|下周|周末)$/u
const qualifier = /(?:待定|待确认|待明确|未确定|拟定|暂定|可能|或由|视情况|如有变|尚未明确|大概|预计|[?？])/u
const openState =
  /^(?:未完成|尚未完成|尚未开始|尚未提交|待办|待处理|待跟进|未开始|未提交|未交付|待执行|进行中|推进中|open|todo|in progress)$/iu
const doneState =
  /^(?:已(?:经)?(?:全部)?(?:完成|办结|结项|关闭|提交|交付|落实|处理完毕)|完成|关闭|办结|done|complete[d]?|closed)$/iu
const cancelledState = /^(?:已(?:经)?取消|取消|已作废|作废|已撤销|撤销|cancelled|canceled)$/iu
const prefixState =
  /^(?:[【\[](已完成|未完成|进行中|已取消|已作废|待确认|暂缓|延期)[】\]]\s*|((?:已完成|未完成|进行中|已取消|已作废|待确认|暂缓|延期))\s*[:：]\s*)/u
const tableFields = [ownerLabel, dueLabel + "|日期", statusLabel].map(
  (part) => new RegExp(`^(?:${part})$`, "iu"),
)
const suffixState = /[（(](已完成|未完成|进行中|已取消|已作废|待确认|暂缓|延期)[）)]\s*$/u

function trimField(s) {
  return s.replace(/^[\s:：]|(?<![\s。；;，,｜|])[\s。；;，,｜|]+$/gu, "").trim()
}

function splitFields(s) {
  return s.replace(/\*{2}|_{2}/gu, "").split(fieldBoundary)
}

function byLabel(values, i, value) {
  if (values[i] === undefined) values[i] = value
  else if (values[i] !== value) values[i] = null
}

function ownerField(s) {
  if (!s || peopleUnknown.test(s) || deictic.test(s) || qualifier.test(s)) return ""
  if (/\s+or\s+|或|\/|／/iu.test(s)) return ""
  return s
}

function dueField(s) {
  return s && !qualifier.test(s) ? (dueValue.exec(s)?.[1] ?? "") : ""
}

function calendarKey(s) {
  const parts = /^(\d{4})[年./-]\s*(\d{1,2})[月./-]\s*(\d{1,2})[日号]?$/u.exec(s)
  if (!parts) return ""
  const [, rawYear, rawMonth, rawDay] = parts
  const year = Number(rawYear),
    month = Number(rawMonth),
    day = Number(rawDay)
  if (year === 0 || month < 1 || month > 12 || day < 1) return ""
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  return day <= days[month - 1] ? [rawYear, rawMonth.padStart(2, "0"), rawDay.padStart(2, "0")].join("-") : ""
}

function rowStatus(raw, mark, section, owner, sortKey, task) {
  if (cancelledState.test(raw)) return "cancelled"
  if (doneState.test(raw)) return "done"
  if (raw !== undefined && !openState.test(raw)) return "uncertain"
  if (mark === "done" || section === "done") {
    if (raw !== undefined || mark === "open") return "uncertain"
    return "done"
  }
  if (section === "cancelled") return raw !== undefined || mark === "open" ? "uncertain" : "cancelled"
  return owner && sortKey && !qualifier.test(task) ? "open" : "uncertain"
}

function makeRow(line, task, values, mark, section) {
  const check = mark === undefined ? checkbox.exec(task) : null
  if (check) {
    mark = checkboxStatus(check)
    task = task.slice(check[0].length)
  }
  const prefix = prefixState.exec(task)
  if (prefix) {
    byLabel(values, 2, prefix[1] ?? prefix[2])
    task = task.slice(prefix[0].length)
  }
  const suffix = suffixState.exec(task)
  if (suffix) {
    byLabel(values, 2, suffix[1])
    task = task.replace(suffixState, "")
  }
  task = trimField(task)
  if (!task || noTask.test(task) || contextLine.test(task) || !/[\p{L}\p{N}]/u.test(task)) return null
  const owner = ownerField(values[0])
  const due = dueField(values[1])
  const sortKey = calendarKey(due)
  return {
    line,
    task,
    owner,
    due,
    sortKey,
    status: rowStatus(values[2], mark, section, owner, sortKey, task),
  }
}

function checkboxStatus(check) {
  return check[1] === " " || check[2] === "☐" ? "open" : "done"
}

function plainRow(line, content, section) {
  const unlisted = content.replace(listMark, "")
  const check = checkbox.exec(unlisted)
  const body = (check ? unlisted.slice(check[0].length) : unlisted).replace(/\*{2}|_{2}/gu, "").trim()
  const labeled = actionLabel.exec(body)
  let source = labeled ? body.slice(labeled[0].length) : body
  if (contextLine.test(source) || fields.some((field) => field.test(source))) return null
  const values = []
  const descriptions = []
  for (const part of splitFields(source)) {
    const index = fields.findIndex((field) => field.test(part))
    if (index === 3) break
    if (index !== -1) {
      const value = trimField(part.replace(fields[index], ""))
      const field = /[（(]/u.test(value) ? value : value.replace(/[）)]$/u, "")
      byLabel(values, index, field)
    } else {
      descriptions.push(part)
    }
  }
  source = descriptions.join(" ")
  const assignment =
    assigned.exec(source) ??
    (!actionVerb.test(source.replace(/^请\s*/u, "")) ? assignedDue.exec(source) : null)
  if (assignment && ownerField(assignment[1])) {
    byLabel(values, 0, assignment[1])
    source = source.slice(assignment[0].length).trim()
  }
  const deadline = beforeDate.exec(source) ?? relative.exec(source)
  if (deadline) {
    const afterDeadline = source.slice(deadline[0].length).replace(/^[\s，,：:]+/u, "")
    if (/^(?:或|到|至)/u.test(afterDeadline)) {
      byLabel(values, 1, null)
    } else {
      byLabel(values, 1, deadline[1] ?? deadline[0])
      source = afterDeadline
    }
  }
  const postfix = dueClause.exec(source)
  if (postfix) {
    byLabel(values, 1, postfix[1])
    source = source.slice(0, postfix.index)
  }
  const mark = check ? checkboxStatus(check) : undefined
  if (!check && !labeled && !assignment && !section && !(values[0] !== undefined && values[1] !== undefined))
    return null
  if (
    !check &&
    !labeled &&
    !assignment &&
    values[0] === undefined &&
    !actionVerb.test(source) &&
    !prefixState.test(source)
  )
    return null
  return makeRow(line, source, values, mark, section)
}

function cells(s) {
  if (!s.includes("|")) return null
  const parts = s.replace(/^\||(?<!\\)\|$/gu, "").split(/(?<!\\)\|/u)
  return parts.length > 1 ? parts.map((part) => part.trim().replace(/\*{2}|_{2}/gu, "")) : null
}

function tableHeader(s) {
  const columns = cells(s)
  if (!columns) return null
  const task = columns.findIndex((name) =>
    /^(?:待办(?:事项|项)?|行动项|任务(?:名称|内容)?|跟进(?:事项|内容)|事项)$/u.test(name),
  )
  const [owner, due, status] = tableFields.map((field) => columns.findIndex((name) => field.test(name)))
  if (task === -1 || (columns[task] === "事项" && owner === -1 && due === -1 && status === -1)) return null
  return { task, owner, due, status, size: columns.length }
}

export function meetingRows(text) {
  const lines = text.split(/\r\n|[\r\n\u2028\u2029]/u)
  const rows = []
  const seen = new Set()
  let fence = ""
  let comment = false
  let section = ""
  let table = null
  let pendingHeader = null
  for (const [index, raw] of lines.entries()) {
    const trimmed = raw.trim()
    const marker = /^(`{3,}|~{3,})/u.exec(trimmed)
    if (fence) {
      if (marker && marker[1][0] === fence[0] && marker[1].length >= fence.length && marker[0] === trimmed)
        fence = ""
      continue
    }
    if (!comment && (marker || /^(?:>|＞)/u.test(trimmed) || /^(?:\t| {4})/u.test(raw))) {
      if (marker) fence = marker[1]
      table = null
      pendingHeader = null
      continue
    }
    let content = ""
    let start = 0
    while (start < raw.length) {
      const boundary = raw.indexOf(comment ? "-->" : "<!--", start)
      if (boundary === -1) {
        if (!comment) content += raw.slice(start)
        break
      }
      if (!comment) content += raw.slice(start, boundary)
      start = boundary + (comment ? 3 : 4)
      comment = !comment
    }
    content = content.trim()
    if (/^(?:>|＞)/u.test(content)) continue
    if (!content) {
      table = null
      pendingHeader = null
      continue
    }
    const heading = /^#{1,6}(?:\s+|(?=\p{Script=Han}))/u.test(content)
    const title = content
      .replace(/^#+\s*/u, "")
      .replace(/(?<![\s#*：:])[\s#*：:]+$/u, "")
      .replace(/^[*\s]+/u, "")
      .replace(/^(?:第?[一二三四五六七八九十]+|\d{1,3})[、.)．）]\s*/u, "")
    const actions = actionHeading.test(title)
    const nextIsUnderline =
      !listMark.test(content) &&
      !checkbox.test(content) &&
      /^\s*(?:={2,}|-{2,})\s*$/u.test(lines[index + 1] ?? "")
    if (heading || actions || otherHeading.test(title) || nextIsUnderline) {
      section =
        title === "已完成事项" ? "done" : title === "已取消事项" ? "cancelled" : actions ? "actions" : ""
      table = null
      pendingHeader = null
      continue
    }
    // A value such as "待办" is also a legal heading. Only a matching
    // Markdown delimiter row makes the current line a new header.
    const header = tableHeader(content)
    const underline = header && cells((lines[index + 1] ?? "").trim())
    if (header && underline?.length === header.size && underline.every((cell) => /^:?-{3,}:?$/u.test(cell))) {
      pendingHeader = header
      table = null
      continue
    }
    const columns = cells(content)
    if (
      pendingHeader &&
      columns?.length === pendingHeader.size &&
      columns.every((cell) => /^:?-{3,}:?$/u.test(cell))
    ) {
      table = pendingHeader
      pendingHeader = null
      continue
    }
    pendingHeader = null
    let row
    if (columns && (table || content.startsWith("|"))) {
      if (table && columns.length === table.size) {
        const values = [columns[table.owner], columns[table.due], columns[table.status] || undefined]
        const task = columns[table.task].replace(/\\\|/gu, "|")
        row = makeRow(index + 1, task, values, undefined, section)
      }
    } else {
      table = null
      row = plainRow(index + 1, content, section)
    }
    if (!row) continue
    // Different ambiguous records can project to the same empty fields.
    const key = JSON.stringify([
      row.task,
      row.owner,
      row.due,
      row.status,
      row.status === "uncertain" ? content : "",
    ])
    if (!seen.has(key)) {
      seen.add(key)
      rows.push(row)
    }
  }
  return rows
}
