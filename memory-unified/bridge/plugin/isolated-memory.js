import { spawn } from "node:child_process"
import path from "node:path"
import { createInterface } from "node:readline"
import { fileURLToPath } from "node:url"

const bridge = fileURLToPath(new URL("../", import.meta.url))
const pendingActions = new Map([
  ["add", "remember"], ["remember", "remember"], ["forget", "forget"],
  ["delete", "forget"], ["remove", "forget"], ["correct", "correct"],
  ["update", "correct"], ["append", "append"], ["revise", "correct"],
  ["mute", "mute"], ["unmute", "unmute"], ["trash", "trash"],
  ["restore", "restore"], ["redact", "redact"], ["expire", "expire"], ["renew", "renew"],
])

export function memoryReview(pending, ticket) {
  const action = pendingActions.get(pending?.action)
  if (!action || typeof pending.token !== "string" || !pending.token || pending.token.length > 512)
    throw Error("invalid memory proposal")
  const { before, after } = pending
  return { ticket, action, before, after }
}

export function spawnIsolatedMemory({ home, book, fixture = false }) {
  const provider = process.env.YUNXI_ISOLATED_PROVIDER ?? "offline"
  if (!/^[a-zA-Z0-9_-]{1,64}$/.test(book) || !["offline", "openai"].includes(provider))
    throw Error("invalid isolated backend configuration")
  if (fixture && provider !== "offline") throw Error("fixture is offline only")
  const script = fixture ? path.join(bridge, "fake-memory.py") : path.resolve(bridge, "../runtime/server.py")
  const env = { PATH: "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", HOME: home, PYTHONNOUSERSITE: "1" }
  // Only the previously authorized credential helper needs the owner's login HOME.
  if (provider === "openai" && process.env.HOME) env.YUNXI_HELPER_HOME = process.env.HOME
  const child = spawn("/usr/bin/env", ["python3", "-B", script, "--book", book, "--provider", provider], {
    cwd: home, env, stdio: ["pipe", "pipe", "ignore"],
  })
  const lines = createInterface({ input: child.stdout })
  let call = null
  let closed = false

  function finish(result) {
    if (!call) return
    const { timer, resolve } = call
    call = null
    clearTimeout(timer)
    resolve(result)
  }

  function close() {
    if (closed) return
    closed = true
    finish({ ok: false, error: "隔离记忆后端连接中断" })
    lines.close()
    child.stdin.end()
    const stop = setTimeout(() => { if (child.exitCode === null) child.kill() }, 2500)
    stop.unref()
  }

  lines.on("line", line => {
    if (!call) {
      close()
      return
    }
    try {
      const result = JSON.parse(line)
      if (line.length > 1024 * 1024 ||
          !(result?.ok === true && typeof result.reply === "string" &&
            (result.pending === null || (result.pending && typeof result.pending === "object"))) &&
          !(result?.ok === false && typeof result.error === "string")) {
        throw Error("invalid isolated response")
      }
      finish(result)
    } catch {
      close()
    }
  })
  lines.on("close", close)
  child.on("error", close)
  child.on("exit", close)
  child.stdin.on("error", close)
  return Object.freeze({
    home,
    get available() { return !closed },
    close,
    async request(request) {
      if (closed || call) return { ok: false, error: "隔离记忆后端未就绪" }
      return new Promise(resolve => {
        call = { resolve, timer: setTimeout(close, 90000) }
        child.stdin.write(JSON.stringify({ ...request, session: "desk" }) + "\n")
      })
    },
  })
}
