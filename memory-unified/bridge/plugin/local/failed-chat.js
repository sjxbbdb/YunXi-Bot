import { randomUUID } from "node:crypto"

// Polling gets only an opaque id. Re-read the original observation on a
// deliberate click, since it can have expired or been forgotten meanwhile.
export function failedChat(available, write) {
  let current, sent, pending
  const recent = new Set()

  function reset() {
    current = sent = null
    pending?.finish({})
  }
  function active() {
    if (!current) return
    const age = Date.now() - current.offer.at
    if (age >= 0 && age <= 86400000 && available(current.session)) return current.id
  }
  function bind(event, session) {
    reset()
    const { at, seq } = event.pendingDraft ?? {}
    if (session && event.session === session && Number.isSafeInteger(at) &&
        typeof seq === "string" && /^[1-9]\d{0,19}$/.test(seq))
      current = { id: randomUUID(), session, offer: { at, seq } }
  }
  return {
    reset, active,
    ready(event, session) {
      bind(event, event.resumed === true && session)
    },
    duplicate: key => recent.has(key),
    begin(ticket, key) {
      reset()
      sent = ticket
      if (typeof key === "string" && key && key.length <= 128) {
        recent.add(key)
        if (recent.size > 64) recent.delete(recent.values().next().value)
      }
    },
    failed(event, session) {
      if (sent && sent === event.ticket && event.degraded === true) bind(event, session)
      sent = null
    },
    async read(id) {
      if (!id || id !== active() || pending) return {}
      const { session, offer } = current
      const ticket = randomUUID()
      const response = await new Promise(resolve => {
        const finish = result => {
          clearTimeout(timer)
          pending = null
          resolve(result)
        }
        const timer = setTimeout(() => finish({}), 3000)
        pending = { ticket, session, finish }
        if (!write({ type: "read_failed_chat", ticket, session, offer })) finish({})
      })
      if (id !== active()) return {}
      const d = response.draft
      if (d === null) current = null
      if (d?.seq !== offer.seq || d.at !== offer.at || typeof d.text !== "string" ||
          !d.text.trim() || Array.from(d.text).length > 4000) return {}
      return { id, text: d.text }
    },
    receive(event) {
      if (pending && event.ticket === pending.ticket && event.session === pending.session)
        pending.finish(event)
    },
  }
}
