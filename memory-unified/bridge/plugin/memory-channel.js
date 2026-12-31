import { randomUUID } from "node:crypto"

// Only a direct panel click may complete an offer. Chat and worker text are never parsed here.
export function decisionPayload(headers, raw, { desktop = false, peer } = {}) {
  const host = headers.host
  // Electron verifies dsh-app://app, strips Origin and Fetch Metadata, and
  // authenticates its requests to the owned host. Never infer Desktop from missing headers.
  const samePanel = desktop
    ? peer?.principal?.kind === "owner" && headers.origin === undefined && headers["sec-fetch-site"] === undefined
    : ["http://" + host, "https://" + host].includes(headers.origin)
  if (
    !host ||
    !samePanel ||
    headers["x-yunxi-panel"] !== "visible" ||
    (headers["sec-fetch-site"] && headers["sec-fetch-site"] !== "same-origin")
  )
    return null
  // Exactly two plain string pairs. Reject duplicate and escaped keys before JSON parsing.
  if (
    raw.length > 256 ||
    !/^\s*\{\s*"[a-z]+"\s*:\s*"[a-z0-9-]+"\s*,\s*"[a-z]+"\s*:\s*"[a-z0-9-]+"\s*\}\s*$/.test(raw)
  )
    return null
  const p = JSON.parse(raw)
  return Object.keys(p).length === 2 &&
    typeof p.ticket === "string" &&
    ["approve", "deny"].includes(p.decision)
    ? p
    : null
}

export function memoryChannel({ isolated = false } = {}) {
  let waiting, offer, hint
  const reset = () => {
    waiting = null
    offer = null
    hint = null
  }
  return {
    reset,
    begin() {
      reset()
      return (waiting = randomUUID())
    },
    // A shortcut can only request a fresh review of this exact exchange.
    // Its ticket can never approve a memory change.
    finish(ticket, message) {
      const valid = waiting && waiting === ticket && message?.role === "assistant"
      reset()
      if (valid) hint = { ticket, message, at: Date.now() }
    },
    suggested(message) {
      if (!hint) return null
      const age = Date.now() - hint.at
      if (message !== hint.message || age < 0 || age >= 300000) hint = null
      return hint?.ticket ?? null
    },
    current: () => (offer ? { ...offer } : null),
    offer(event) {
      if (!waiting || event?.ticket !== waiting) return false
      const { ticket, action, before, after } = event
      if (isolated) {
        if (!["remember", "forget", "correct", "append", "mute", "unmute", "trash", "restore", "redact", "expire", "renew"].includes(action) ||
            [before, after].some(s => typeof s !== "string" || s.length > 4000 || /[\x00-\x08\x0B-\x1F]/.test(s)) ||
            !(before.trim() || after.trim()) ||
            (!before.trim() && action !== "remember") ||
            (!after.trim() && !["forget", "trash", "redact"].includes(action)))
          return false
      } else if (
        !["remember", "forget", "correct", "checkin", "reschedule", "unbook"].includes(action) ||
        [before, after].some((s) => typeof s !== "string" || s.length > 1000 || /[\x00-\x1F]/.test(s)) ||
        Boolean(before) !== !["remember", "checkin"].includes(action) ||
        Boolean(after) !== !["forget", "unbook"].includes(action)
      )
        return false
      offer = { ticket, action, before, after }
      waiting = null
      return true
    },
    take(p) {
      if (
        !offer ||
        !p ||
        Object.keys(p).length !== 2 ||
        !["approve", "deny"].includes(p.decision) ||
        offer.ticket !== p.ticket
      )
        return null
      reset()
      return { type: "memory_decision", ticket: p.ticket, decision: p.decision }
    },
  }
}
