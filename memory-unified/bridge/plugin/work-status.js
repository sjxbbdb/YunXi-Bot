// The companion has no authority to infer Worker state from chat history.
// Match only a direct question about delegated work. Personal plans, quoted
// speech, historical lookups and requests to see actual results stay separate.
import { reminderLabel } from "./local-time.js"

export function workStatusQuery(text, hasWork) {
  if (text.length > 100 || /[\r\n]/.test(text)) return null
  let q = text.replace(/[。？！?!，, \t]/gu, "").replace(/^云熙/, "")
  const hold = /(?:先|暂时)?(?:别|不要|不用)(?:告诉我|说|报|汇报)结果(?:了)?/u
  const restriction = q.match(hold)?.[0]
  if (restriction && (q.startsWith(restriction) || q.endsWith(restriction))) q = q.replace(restriction, "")
  else if (restriction) return null
  q = q.replace(/^(?:请|麻烦)?(?:帮我|给我)?(?:查一下|查查|看看|看一下|说说|报一下|告诉我)?/, "")
  const only = /^(?:只|就)(?:看|问|说|告诉我|报|汇报)(?:一下)?(?:工作|任务|查询)?的?(?:进度|状态)$/.test(q)
  const request = scope => ({ scope, hold: Boolean(restriction || only) })
  if (/^(?:我|你)?(?:现在|目前)?还?有(?:没有)?(?:哪些|什么|几条|多少条)?(?:工作|任务)?结果提醒(?:吗|呢)?$/.test(q))
    return request("reminders")

  const pending = q.replace(/^(?:现在|目前|当前)?(?:你(?:现在|目前|手头|手上|这边)?)?还?有(?:没有)?(?:哪些|什么|几件|多少|几项)?/, "")
  if (pending !== q && (
    /^(?:任务|工作|事|事情)?还?(?:没|没有|未)(?:办完|完成|做完|处理完|办好|处理好|汇报|回报)(?:的)?(?:工作结果|任务结果|结果|任务|工作|事|事情)?(?:吗|呢)?$/.test(pending) ||
    /^(?:工作|任务)?结果还?没(?:跟我说|告诉我|汇报|回报)(?:吗|呢)?$/.test(pending) ||
    /^没(?:跟我说|告诉我)的(?:工作|任务)?结果(?:吗|呢)?$/.test(pending) ||
    /^(?:待处理|待汇报|待回报|没做完的|在办的|在做的|在跑的|进行中的)?(?:任务|工作|工作结果)(?:吗|呢)?$/.test(pending) ||
    (/你(?:手头|手上|这边)/.test(q) && /^事(?:情)?(?:吗|呢)?$/.test(pending))
  )) return request("open")
  const subject = /^(?:现在|当前|刚才|上次|这次|最新|最新一次)?的?(?:工作|任务|查询)的?/
  const progress = /^(?:进度|状态|进展)(?:如何|呢|怎么样了?|到哪了)?$/
  const question = q.replace(subject, "")
  if (only || (hasWork && progress.test(q.replace(/^(?:现在|目前)/, ""))) ||
      (q !== question && (progress.test(question) ||
        /^(?:怎么样了|完成了吗|办完了吗|有结果了吗|查到了吗|好了吗|办好了吗|做到哪了|到哪了|查好了没|查得怎么样了)$/.test(question))))
    return request("progress")
  return null
}

// Never interpolate a label, reply, file, document excerpt or a fact here.
// Even successful work must pass a fresh source check before being shown.
function progress(r) {
  switch (r.status) {
    case "running": return "还在查。"
    case "cancelling": return "已申请停止，后台还没确认。"
  }
  const state = {
    done: "已有回执", partial: "只收到部分回执", failed: "执行失败",
    cancelled: "后台已确认停止", unverified: "结果未核实", unknown: "状态未确认",
  }[r.status] ?? "状态未确认"
  return state + (r.delivered ? "，已汇报。" : "，待汇报。")
}

export function workStatus(scope, record, paused, now, computer = "") {
  const m = record?.reminder
  const lines = []
  if (scope !== "reminders") {
    // A pending desktop action is independent of the record worker. Only
    // show its phase here, never the app, request text, or result itself.
    if (computer) lines.push(computer)
    if (record && ((scope === "progress" && !computer) || !record.delivered || record.status === "unknown" ||
        ["running", "cancelling", "failed", "partial", "unverified"].includes(record.status)))
      lines.push("当前任务" + progress(record))
    if (record?.pendingReport)
      lines.push("之前的提醒已取消，" + progress(record.pendingReport) + "想看可以问「之前提醒的结果呢」。")
  }
  if (m) {
    const previous = m.subject
    const subject = previous ? "之前那项任务" : "当前任务"
    const when = reminderLabel(m) + (now >= m.at ? " 已到点" : "")
    const detail = previous && !previous.delivered && scope !== "reminders" ? progress(previous) : ""
    const action = m.deferred ? "，已暂缓。" : "。"
    const label = (previous ?? record).delivered ? "已汇报，约好再提醒" : detail ? "提醒时间" : "的结果提醒"
    if (previous?.sheetItem) lines.push("待办清单第 " + previous.sheetItem + " 条的跟进提醒 " + when + action)
    else lines.push(subject + detail + label + " " + when + action)
  }
  if (!lines.length)
    lines.push(scope === "reminders" ? "现在没有约好的工作结果提醒。" : "我这边没有正在办或待汇报的工作。")
  if (paused && scope !== "reminders" && (!m || m.deferred || m.subject))
    lines.push((m?.deferred ? "" : m?.subject ? "当前任务的汇报已暂缓。" : "工作汇报已暂缓。") + "恢复时说「现在可以说结果了」。")
  return lines.join("\n")
}
