import { randomUUID } from "node:crypto"

// The owner must still be in the same quiet, foreground chat after the Rust
// preflight. This gate receives no worker payload or personal history.
export function checkinGate(write, now = () => performance.now()) {
  let session, probe, submitted, next = -Infinity
  let pause, uncertain = false
  function finishPause(saved) {
    if (!pause) return
    clearTimeout(pause.timer)
    uncertain = !saved
    pause.resolve(saved)
    pause = null
  }
  const same = (m, frame) => Boolean(frame && session && m?.session === session && m.ticket === frame.ticket)
  return {
    bind(id) {
      finishPause(false)
      uncertain = false
      session = typeof id === "string" && /^chat-[a-zA-Z0-9_-]{1,59}$/.test(id) && !id.endsWith("-work") ? id : null
      probe = submitted = null
      next = -Infinity
    },
    activity() {
      probe = submitted = null
      if (session) write({ type: "panel_activity", session, quiet: false })
    },
    pausing: () => Boolean(pause),
    pause() {
      probe = submitted = null
      if (!session || pause) return Promise.resolve(false)
      const ticket = randomUUID()
      return new Promise(resolve => {
        pause = { ticket, resolve, timer: setTimeout(() => finishPause(false), 4000) }
        if (write({ type: "panel_activity", session, quiet: true, ticket }) === false) finishPause(false)
      })
    },
    paused(m) {
      if (!same(m, pause)) return
      finishPause(m.type === "checkin_paused" && m.degraded === undefined)
    },
    poll(allowed) {
      if (!allowed || !session || pause || uncertain) { probe = submitted = null; return }
      const t = now()
      if (submitted && t - submitted.at >= 4000) submitted = null
      // The reply can arrive between a quiet frame and the first keystroke.
      // Present it only on a new eligible frame, never in a work or chat reply.
      if (submitted?.message) {
        const {message} = submitted
        submitted = null
        return message
      }
      if (probe && t - probe.at >= 4000) probe = null
      if (probe?.ready) {
        const { ticket } = probe
        probe = null
        if (write({ type: "checkin_commit", session, ticket }) !== false) submitted = {ticket,at:t}
        return
      }
      if (t < next) return
      next = t + 60000
      const ticket = randomUUID()
      probe = { ticket, at: t }
      write({type:"checkin_probe",session,ticket})
    },
    ready(m) {
      if (!same(m,probe) || probe.ready || now() - probe.at >= 4000) return false
      return (probe.ready = true)
    },
    accept(m) {
      if (!same(m,submitted) || submitted.message || now() - submitted.at >= 4000
        || typeof m.id !== "string" || !m.id.startsWith("panel-" + session + "-")
        || !/^[1-9][0-9]{0,19}$/.test(m.id.slice(session.length+7))
        || typeof m.text !== "string" || !m.text.endsWith("？") || m.text.length > 160) return false
      submitted.message = {id:m.id,role:"assistant",text:m.text}
      return true
    },
  }
}
