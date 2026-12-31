// Keep the original checkpoint pending until the matching foreground bubble
// has been rendered. A lost response or a new process can only re-offer it,
// never dispatch the worker again.
import { randomUUID } from "node:crypto"
import { noteBrief } from "./document-brief.js"
import { documentDelivery } from "./document.js"
import { noticeHint } from "./work-notice.js"
import { reminderLabel } from "./local-time.js"
import { followup } from "./receipts.js"

const active = (r) => r.status === "running" || r.status === "cancelling"

export function reminderDue(record) {
  const m = record?.reminder
  return Boolean(m && !m.deferred && Date.now() >= m.at && (m.subject || !active(record)))
}

export function workDelivery({ current, available, verify, commit, emit, listening = () => false }) {
  const openedAt = Date.now()
  let pending, requested, extra

  // A parked answer can outlive a change to the *other* active job. Never
  // reinterpret it as a request for whichever job is current on reconnect.
  function matches(view) {
    const record = current()
    if (!record || !view) return false
    if (view.report) return view.report === record.pendingReport
    if (view.reminder) return view.reminder === record.reminder
    return view.record === record
  }

  function plan(confirming = false) {
    const record = current()
    if (!record || !available()) return null
    if (requested?.report && requested.report === record.pendingReport) {
      const { pendingReport, ...rest } = record
      const source = verify(pendingReport)
      return {
        binding: pendingReport,
        next: { ...rest, lastSpoken: { ...source, delivered: true } },
        text: "之前暂存的结果。" + documentDelivery(source),
      }
    }
    const manual = requested?.record === record
    // Recheck on the display ACK, too. An offer may predate a new pause.
    const m = record.reminder
    const release = m && requested?.reminder === m
    if (!manual && !release && listening()) return null
    // An old appointment can mature while another worker is running. It
    // releases just its own subject, leaving the current job and hold intact.
    if (!manual && reminderDue(record)) {
      const source = verify({ ...(m.subject ?? record), delivered: false })
      const { reminder, ...rest } = m.subject ? record : source
      const next = {
        ...rest,
        ...(m.subject ? { lastSpoken: { ...source, delivered: true } } : {}),
        held: m.subject ? record.held : false,
        delivered: m.subject ? record.delivered : true,
      }
      // Keep the wording for an ACK of the frame just rendered. A new
      // offer after typing or focus loss must use the current lateness.
      const reason = openedAt > m.at
        ? "重新打开会话时已经过了约定时间，现在补给你。"
        : "之前没确认送达，现在补给你。"
      const timing = confirming && pending?.binding === m ? pending.timing : Date.now() - m.at >= 60000
        ? "原定 " + reminderLabel(m) + " 的提醒晚到了。" + reason
        : "到约好的时间了。"
      const repeat = m.subject?.sheetItem ? "提醒你跟进这条待办。\n" :
        (m.subject ?? record).delivered ? "按约再提醒你一次。" : ""
      return { binding: m, timing, next, text: timing + repeat + noticeHint(m) + documentDelivery(source) }
    }
    if (active(record) || record.delivered || (record.held && !manual)) return null
    const source = verify(record)
    const next = { ...source, delivered: true, lastSpoken: undefined }
    // Explicitly asking to see a held result once does not revoke quiet.
    const question = manual ? requested.question : ""
    const specific = manual && followup(question, source)
    const full = documentDelivery(source)
    const text = (source.fact?.brief || source.fact?.sheet || source.fact?.mail) && specific === source.reply ? full : specific || full
    // A targeted answer while quiet does not consume a different, still pending overview.
    if (source.held && (source.fact?.brief || source.fact?.sheet || source.fact?.mail) && text !== full) next.delivered = false
    return {
      binding: record,
      next,
      text,
      question,
      excerpt: !manual && extra?.record === record ? extra.text : null,
    }
  }

  function offer() {
    const p = plan()
    if (!p) {
      pending = null
      return null
    }
    // Revalidate on every offer and confirmation. An unrelated job can have
    // advanced since a reminder was shown, so never save a cached next state.
    if (pending?.binding !== p.binding || pending.text !== p.text || pending.excerpt !== p.excerpt) {
      const id = "work-" + randomUUID()
      const rows = []
      if (p.excerpt) rows.push({ id: id + "-source", role: "worker", text: p.excerpt })
      rows.push({ id, role: "assistant", text: p.text })
      pending = { binding: p.binding, timing: p.timing, text: p.text, excerpt: p.excerpt, frame: { id, rows } }
    }
    return pending.frame
  }
  return {
    offer,
    requestReminder() {
      requested = { reminder: current().reminder }
      pending = null
    },
    // Only an explicitly opted-in, now-background reminder may retire
    // its own unacknowledged foreground offer. Never retire a manual view.
    canNotify() {
      if (matches(requested)) return false
      if (pending?.binding === current().reminder) pending = null
      return !pending
    },
    request(question, report) {
      requested = report ? { report } : { record: current(), question }
      pending = null
    },
    excerpt(text) {
      extra = text ? { record: current(), text } : null
    },
    // Only the verified auto-reconnect path can hold this callback, in
    // memory. It carries neither a rendered frame nor approval to run work.
    captureView() {
      const view = requested
      if (!matches(view)) return
      return () => {
        if (requested || pending || !available() || !matches(view)) return false
        requested = view
        return true
      }
    },
    reset() {
      pending = requested = extra = null
    },
    displayed(id) {
      if (!pending || typeof id !== "string" || id !== pending.frame.id) return false
      const p = plan(true)
      if (!p || p.binding !== pending.binding || p.text !== pending.text || p.excerpt !== pending.excerpt) {
        pending = null
        return false
      }
      if (!commit(p.next)) return false
      noteBrief((p.next.lastSpoken ?? p.next).fact, p.question ?? "")
      const { rows } = pending.frame
      pending = requested = extra = null
      for (const row of rows) emit(row.role, row.text, true, row.id)
      return true
    },
    get waiting() {
      return Boolean(pending || matches(requested))
    },
  }
}
