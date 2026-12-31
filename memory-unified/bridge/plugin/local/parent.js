// This auxiliary entry is installed only in the separate local preview profile.
import fs from "node:fs"
import path from "node:path"
import { cloudModel } from "./openai.mjs"

// DSH onboarding may change its account default. Select only the launcher's
// named loopback provider for YunXi, without editing the user's DSH settings.
export function cloudAgentOptions() {
  const launch = process.env.YUNXI_OPENAI_LAUNCH
  if (!launch) return null
  if (launch !== process.env.YUNXI_DESKTOP_LAUNCH || process.env.YUNXI_HISTORY_LAUNCH !== undefined)
    throw Error("云端窗口身份不符")
  return { provider: "yunxi-openai", model: cloudModel }
}

export function startPreviewParent(ctx) {
  const id = process.env.YUNXI_DSH_PARENT
  if (!id || !process.env.YUNXI_LOCAL_PREVIEW || !process.env.YUNXI_BOT_HOME)
    throw Error("Missing local preview configuration")
  const marker = path.join(process.env.YUNXI_BOT_HOME, "work", "local-parent.json")
  let stopped = false,
    handle,
    timer,
    pending
  let attempts = 0
  async function start() {
    const rows = await ctx.agentPresets.list()
    if (stopped) return
    if (
      !rows.some((r) => r.id === "chat" && !r.broken) ||
      !rows.some((r) => r.id === "yunxi-readonly" && !r.broken)
    ) {
      if (++attempts > 40) throw Error("preset unavailable")
      timer = setTimeout(tryStart, 250)
      return
    }
    const cloud = cloudAgentOptions()
    const agentOptions = cloud ?? ctx.agentDefaultModel.currentSelection()
    if (!cloud && (agentOptions.provider !== "local-qwen" || agentOptions.model !== process.env.YUNXI_LOCAL_MODEL))
      throw Error("Local default not selected")
    const setup = (agentCtx) => ctx.agentPresets.mount(agentCtx, "chat").then(() => undefined)
    // The desktop host starts in its profile directory. DSH children inherit the parent cwd.
    const workspace = path.join(process.env.YUNXI_BOT_HOME, "work", "worker")
    for (const dir of [path.dirname(workspace), workspace])
      if (!fs.lstatSync(dir).isDirectory()) throw Error("Missing work directory")
    const resume = fs.existsSync(marker)
    if (resume) {
      if (JSON.parse(fs.readFileSync(marker, "utf8")).id !== id) throw Error("Wrong root")
      handle = await ctx.agents.resume({ resumeSessionId: id, agentOptions, setup })
    } else {
      handle = await ctx.agents.create({
        sessionId: id,
        meta: { cwd: fs.realpathSync(workspace), agentPreset: "chat" },
        agentOptions,
        setup,
      })
      fs.writeFileSync(marker, JSON.stringify({ id }), { flag: "wx", mode: 0o600 })
    }
    console.info(resume ? "[yunxi] resumed local parent" : "[yunxi] created local parent")
  }
  function tryStart() {
    pending = start().catch(() => console.error("[yunxi] local parent unavailable"))
  }
  // Mounting presets needs the loader to return from this plugin first.
  timer = setTimeout(tryStart, 200)
  ctx.effect(() => async () => {
    stopped = true
    clearTimeout(timer)
    await pending
    await handle?.dispose()
  })
}
