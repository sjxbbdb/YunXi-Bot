import { randomUUID } from "node:crypto"

// This channel has a closed vocabulary. No general tool name or model-authored command reaches stdin.
export function calendarClient(write) {
  let pending
  function cancel() {
    if (pending) pending.end()
  }
  function receive(event) {
    if (!pending || event?.id !== pending.id) return
    if (
      event.ok !== true ||
      !Array.isArray(event.items) ||
      typeof event.truncated !== "boolean" ||
      event.items.length > 200 ||
      event.items.some(
        (e) =>
          !e ||
          typeof e.title !== "string" ||
          typeof e.start !== "string" ||
          typeof e.end !== "string" ||
          typeof e.all_day !== "boolean",
      )
    ) {
      pending.end()
      return
    }
    pending.end({
      items: event.items.map(({ title, start, end, all_day }) => ({ title, start, end, all_day })),
      truncated: event.truncated,
    })
  }
  const read = ({ start, end }, signal) =>
    new Promise((resolve, reject) => {
      if (pending || signal?.aborted) return reject(Error("calendar unavailable"))
      const id = randomUUID()
      const abort = () => endRequest()
      const timeout = setTimeout(abort, 45000)
      function endRequest(result) {
        if (pending?.id !== id) return
        pending = null
        signal?.removeEventListener("abort", abort)
        clearTimeout(timeout)
        if (result) resolve(result)
        else reject(Error("calendar not confirmed"))
      }
      pending = { id, end: endRequest }
      signal?.addEventListener("abort", abort, { once: true })
      try {
        if (!write({ type: "calendar_window", id, start, end })) endRequest()
      } catch {
        endRequest()
      }
    })
  return { read, receive, cancel }
}
