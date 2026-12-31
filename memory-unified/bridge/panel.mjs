import fs from "node:fs"
import path from "node:path"
import { Readable } from "node:stream"
import { createInterface } from "node:readline"
import { setTimeout as pause } from "node:timers/promises"
import { fileURLToPath } from "node:url"
import { apply } from "./plugin/index.js"
import { apply as applyReader } from "./plugin/reader.js"
import { spawnIsolatedMemory } from "./plugin/isolated-memory.js"

const bridge = fileURLToPath(new URL(".", import.meta.url))
const fixture = [{ item: "演示纸", code: "DEMO-001", qty: 3 }, { item: "演示笔", code: "DEMO-002", qty: 9 }]
const readyPanel = { "x-yunxi-panel": "visible", "x-yunxi-work": "ready" }

export function createPanel({ book, fake = false }) {
  // HOME is unique per panel launch. Only the explicitly selected experiment
  // book can survive restarts, and it is stored by the experiment runtime.
  const home = fs.mkdtempSync(path.join(bridge, "panel-"))
  const inbox = path.join(home, "work", "inbox")
  fs.mkdirSync(inbox, { recursive: true, mode: 0o700 })
  fs.writeFileSync(path.join(inbox, "库存.json"), JSON.stringify(fixture))
  const backend = spawnIsolatedMemory({ home, book, fixture: fake })
  let reader
  let route
  let serial = 0
  const disposers = []
  const jobs = []
  const owner = { id: "isolated-dsh-owner", session: { header: { id: "isolated-dsh-owner" } } }
  applyReader({ tools: { register(def) { reader = def } } })
  try {
    apply({
      agentPresets: {
        async register(preset) {
          if (preset.id !== "yunxi-readonly") throw Error("invalid isolated worker preset")
          return () => {}
        },
        list() { return [{ id: "yunxi-readonly" }] },
      },
      webServer: {
        register(def) {
          if (def.path !== "/yunxi-bridge" || def.auth !== "required") throw Error("invalid panel bridge")
          route = def.handler
          return () => { route = null }
        },
      },
      effect(init) { disposers.push(init()) },
      agents: { get: id => id === owner.id ? owner : null, list: () => [owner] },
      subagents: {
        async startActivation(spec) {
          if (spec.agentPreset !== "yunxi-readonly" || spec.parent !== owner ||
              spec.cwd !== path.join(home, "work", "worker") || !reader)
            throw Error("Real DSH execution is disabled")
          const childId = "isolated-worker-" + (jobs.length + 1)
          jobs.push({ childId, preset: spec.agentPreset, prompt: spec.prompt })
          // The real work lane installs the read capability after activation.
          // Wait one turn, then call the real reader with that same child ID.
          const result = pause(0).then(async () => {
            const evidence = await reader.execute({}, { agent: { id: childId }, signal: spec.signal })
            const { item, code, qty } = JSON.parse(evidence)
            return { stopReason: "completed", output: [{ type: "text", text: JSON.stringify({ item, code, qty }) }] }
          })
          return { childId, result, dispose: async () => {} }
        },
      },
    }, backend)
  } catch (error) {
    backend.close()
    throw error
  }

  async function raw(key, body, { headers = readyPanel, principal = "owner" } = {}) {
    if (!route) throw Error("panel route closed")
    const req = Readable.from(body ? [Buffer.from(JSON.stringify(body))] : [])
    Object.assign(req, {
      method: body ? "POST" : "GET",
      url: "/yunxi-bridge/" + key,
      headers: { host: "localhost", "content-type": "application/json", ...headers },
      socket: { remoteAddress: "127.0.0.1" },
    })
    let status, result
    await route(req, {
      writeHead(code) { status = code },
      end(json) { result = JSON.parse(json) },
    }, { principal: { kind: principal } })
    return { status, ...result }
  }

  return {
    home, jobs, raw,
    send: text => raw("send", { text, requestId: "isolated-turn-" + ++serial }),
    decision: (ticket, decision) => raw("memory-decision", { ticket, decision }),
    state: () => raw("state"),
    async workResult() {
      for (let i = 0; i < 100; i++) {
        const state = await raw("state")
        if (state.workOffer) return raw("work-displayed", { id: state.workOffer })
        if (!state.worker || state.worker.status !== "running") return state
        await pause(20)
      }
      throw Error("timed out waiting for the isolated worker")
    },
    close() {
      for (const dispose of disposers.reverse()) dispose()
      backend.close()
    },
  }
}

export async function main() {
  const [book, mode, ...extra] = process.argv.slice(2)
  if (!book || (mode && mode !== "--fixture") || extra.length)
    throw Error("Usage: node panel.mjs <book> [--fixture]")
  const panel = createPanel({ book, fake: mode === "--fixture" })
  const lines = createInterface({ input: process.stdin })
  try {
    for await (const line of lines) {
      const event = JSON.parse(line)
      let result
      switch (event.event) {
        case "send":
          if (typeof event.text !== "string") throw Error("send requires text")
          result = await panel.send(event.text)
          break
        case "state":
          result = await panel.state()
          break
        case "work-result":
          result = await panel.workResult()
          break
        case "memory-click":
          if (typeof event.ticket !== "string" || !["approve", "deny"].includes(event.decision))
            throw Error("memory-click requires the current panel ticket and explicit decision")
          result = await panel.decision(event.ticket, event.decision)
          break
        default:
          throw Error("unknown panel event")
      }
      process.stdout.write(JSON.stringify(result) + "\n")
    }
  } finally {
    lines.close()
    panel.close()
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1]))
  await main()
