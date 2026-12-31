// A background alert belongs to one time and one explicit owner decision.
// The foreground delivery protocol alone acknowledges the actual result.
import { randomUUID } from "node:crypto"
import { reminderLabel } from "./local-time.js"

const replies = new Set(["confirmed", "handed_off", "failed", "blocked"])
const allowedStates = new Set(["off", "on", "attempted", "unknown", "expired", ...replies])
export const newNotice = (workId, enabled = false) => ({
  ticket: randomUUID(),
  workId,
  state: enabled ? "on" : "off",
})
export const validNotice = (n) =>
  n &&
  typeof n === "object" &&
  !Array.isArray(n) &&
  Object.keys(n).length === 3 &&
  typeof n.workId === "string" &&
  typeof n.ticket === "string" &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(n.ticket) &&
  allowedStates.has(n.state)

export function noticeHint(m) {
  switch (m?.system?.state) {
    case "blocked":
      return "Mac 通知权限未开启，结果留在这里。"
    case "failed":
      return "Mac 通知投递失败，结果留在这里。"
    case "expired":
      return "错过了后台通知时间，回来再补给你。"
    case "handed_off":
      return "已交给 Mac，但没能核实通知中心的记录。"
    case "unknown":
    case "attempted":
      return "未能确认 Mac 通知是否送达，不再重复发送。"
    default:
      return ""
  }
}

export function workNotice({ current, available, eligible, replace, submit, log }) {
  function view() {
    const m = current()
    const n = m?.system
    if (!available() || !n || m.deferred || Date.now() >= m.at || !["off", "on"].includes(n.state))
      return null
    return { ticket: n.ticket, enabled: n.state === "on", label: reminderLabel(m) }
  }
  function decide(choice) {
    const v = view()
    if (!v || choice?.ticket !== v.ticket || choice.decision !== (v.enabled ? "deny" : "approve"))
      return false
    // Rotate the decision token even when simply switching back to chat only.
    return replace(newNotice(current().system.workId, !v.enabled))
  }
  function settle(id, state) {
    const n = current()?.system
    if (!id || n?.ticket !== id || n.state !== "attempted") return false
    if (state !== "confirmed") log("[degraded] background reminder " + state)
    return replace({ ...n, state })
  }
  function receive(event) {
    if (event?.type !== "work_notice") return false
    const ok = replies.has(event.outcome) && event.degraded === (event.outcome !== "confirmed")
    return settle(event.id, ok ? event.outcome : "unknown")
  }
  function poll(background) {
    const m = current(),
      n = m?.system
    if (background !== true || n?.state !== "on" || m.deferred || !available() || !eligible()) return
    const elapsed = Date.now() - m.at
    if (elapsed < 0) return
    if (elapsed > 90000) {
      if (replace({ ...n, state: "expired" })) log("[degraded] background reminder expired")
      return
    }
    if (!replace({ ...n, state: "attempted" })) return
    let sent = false
    try {
      sent = submit({ type: "work_notice", id: n.ticket, at: m.at }) === true
    } catch {}
    if (!sent) settle(n.ticket, "unknown")
  }
  return { view, decide, poll, receive }
}
