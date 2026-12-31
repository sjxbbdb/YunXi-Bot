// 云熙主模式 · Host half
//
// 负责：
//   - 给 DSH Client 的云熙 main 页提供同源桥接（/yunxi-bridge/*）
//   - 启动 / 回收现有的 YunXi-Bot chat-server（桌面陪伴对话）
//   - 维护一份 UI 可直接渲染的 state 快照（messages / status / busy / route）
//
// 聊天和工作独立占用。每次发送均明确回执，未受理的草稿留给发送方。

import { execFile, spawn } from "node:child_process"
import { promisify } from "node:util"
import fs from "node:fs"
import path from "node:path"
import { failedChat } from "./local/failed-chat.js"
import { startPreviewParent } from "./local/parent.js"
import { computerDesk, computerRequest, systemReport } from "./computer.js"
import { calendarClient } from "./calendar-client.js"
import { memoryChannel, decisionPayload } from "./memory-channel.js"
import { checkinGate } from "./checkin.js"
import { tableRequest } from "./table-query.js"
import { digest } from "./work-source.js"
import { workPosition, verifiedOffsets } from "./work-position.js"
import { workLane, cancel as cancelWork } from "./work.js"
import { memoryReview } from "./isolated-memory.js"

export const inject = ["webServer", "agents", "subagents", "agentPresets", "agentDefaultModel"]

const BRIDGE = "/yunxi-bridge"

function previewBackend(root) {
  const build = process.env.YUNXI_OPENAI_LAUNCH ? "yunxi-openai-build" : process.env.YUNXI_DESKTOP_LAUNCH ? "yunxi-voice-build" : "yunxi-companion-build"
  return path.join(root, "data", "acceptance", build, "release", "yunxi-bot")
}

function findRepoRoot() {
  const candidates = []
  const push = (p) => {
    if (!p) return
    const resolved = path.resolve(p)
    if (!candidates.includes(resolved)) candidates.push(resolved)
  }

  push(process.env.YUNXI_REPO_ROOT)
  push(process.cwd())

  for (const base of [process.cwd(), process.env.YUNXI_REPO_ROOT].filter(Boolean)) {
    let cur = path.resolve(base)
    for (let i = 0; i < 8; i += 1) {
      push(cur)
      const parent = path.dirname(cur)
      if (parent === cur) break
      cur = parent
    }
  }

  for (const candidate of candidates) {
    try {
      const binary = process.env.YUNXI_LOCAL_PREVIEW === "1" && process.env.YUNXI_REVIEW_MEMORY === "1"
        ? previewBackend(candidate)
        : path.join(candidate, "target", "release", "yunxi-bot")
      if (fs.existsSync(binary)) return candidate
    } catch {
      // ignore unreadable candidate
    }
  }
  return null
}

function readJson(req, decision = null) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let size = 0
    req.on("data", (chunk) => {
      size += chunk.length
      if (size > 1024 * 1024) {
        reject(new Error("request body too large"))
        req.destroy()
        return
      }
      chunks.push(Buffer.from(chunk))
    })
    req.on("end", () => {
      const data = Buffer.concat(chunks).toString("utf8")
      if (decision) return resolve(decisionPayload(req.headers, data, decision))
      if (!data.trim()) {
        resolve({})
        return
      }
      try {
        resolve(JSON.parse(data))
      } catch (error) {
        reject(error)
      }
    })
    req.on("error", reject)
  })
}

function writeJson(res, status, value) {
  const body = JSON.stringify(value)
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
    "content-length": Buffer.byteLength(body),
  })
  res.end(body)
}

function panelRequest(req, peer, desktopBoot) {
  const origin = req.headers.origin
  const host = String(req.headers.host ?? "")
  const remote = req.socket?.remoteAddress
  return !((desktopBoot && peer?.principal?.kind !== "owner") ||
      (remote && !/^(?:::1|(?:::ffff:)?127\.0\.0\.1)$/.test(remote)) ||
      !/^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?$/i.test(host) ||
      (origin && origin !== "http://" + host && origin !== "https://" + host) ||
      req.headers["sec-fetch-site"] === "cross-site" ||
      (req.method === "POST" && !/^application\/json(?:\s*;|$)/i.test(req.headers["content-type"] ?? "")))
}

export function apply(ctx, isolatedMemory) {
  if (!isolatedMemory?.home || typeof isolatedMemory.request !== "function" ||
      Object.keys(process.env).some(k => /^(?:YUNXI_(?!ISOLATED_PROVIDER$)|DSH_)/.test(k))) {
    throw Error("This plugin copy requires an isolated memory backend and a clean host")
  }
  const state = {
    connected: false,
    status: "正在唤醒云熙…",
    effort: "auto",
    busy: false,
    streaming: false,
    route: null,
    worker: null,
    messages: [],
  }

  let child = null
  let started = false
  let bootAttempted = false
  let conversation = null
  let recovery = null
  let lastRetry = -Infinity
  let stdoutBuffer = ""
  let stderrBuffer = ""
  let firstStatePollLogged = false
  let statePollCount = 0
  let clientPollCount = 0
  let streamingId = null
  let serial = 0
  let repoRoot = null
  let dataDir = null
  let logPath = null

  const nextId = (prefix = "m") => {
    serial += 1
    return `${prefix}-${Date.now()}-${serial}`
  }

  const appendLog = (line) => {
    try {
      if (!logPath) return
      fs.mkdirSync(path.dirname(logPath), { recursive: true })
      fs.appendFileSync(logPath, `${new Date().toISOString()} ${line}\n`)
    } catch {
      // logging must never break chat
    }
  }

  const reviewEnabled = process.env.YUNXI_LOCAL_PREVIEW === "1" && process.env.YUNXI_REVIEW_MEMORY === "1"
  const desktopBoot = isolatedMemory ? "isolated-memory" : reviewEnabled && process.env.YUNXI_DESKTOP_LAUNCH
  const cloud=Boolean(process.env.YUNXI_OPENAI_LAUNCH)
  if(cloud&&(!desktopBoot||process.env.YUNXI_OPENAI_LAUNCH!==desktopBoot))throw Error("云端窗口身份不符")
  // A history window must not register the worker, recover pending actions
  // or let a stale renderer reach any of the ordinary mutation routes.
  if (process.env.YUNXI_HISTORY_LAUNCH !== undefined) {
    if (!cloud || !/^[a-f0-9-]{36}$/.test(desktopBoot) || process.env.YUNXI_HISTORY_LAUNCH !== desktopBoot ||
        process.env.YUNXI_CHAT_TICKET !== undefined || process.env.YUNXI_WORKER_TICKET !== undefined)
      throw Error("本机记录窗口身份不符")
    const root = process.env.YUNXI_REPO_ROOT
    const home = path.join(root, "data/acceptance/yunxi-local-desktop/yunxi")
    if (!path.isAbsolute(root) || home !== process.env.YUNXI_BOT_HOME) throw Error("本机记录目录不符")
    logPath = path.join(home, "logs", "dsh-yunxi-bridge.log")
    const readHistory = async () => {
      const view = { historyOnly: true, desktopPreview: true, connected: false,
        status: "本机聊天记录 · OpenAI 未连接", messages: [] }
      try {
        const { stdout } = await promisify(execFile)(previewBackend(root), ["chat-server", "--desktop-history"],
          { timeout: 8000, maxBuffer: 8 * 1024 * 1024 })
        const event = JSON.parse(stdout)
        if (event?.type !== "desktop_history" || !Array.isArray(event.messages) || event.messages.length > 200)
          throw Error()
        view.messages = event.messages.map((m, i) => {
          if (!["user", "assistant"].includes(m?.role) || typeof m.text !== "string") throw Error()
          return { id: "history-" + i, role: m.role, text: m.text }
        })
      } catch {
        view.degraded = true
        appendLog("[degraded] desktop history unavailable")
      }
      appendLog("[desktop] history " + desktopBoot)
      return view
    }
    let view
    ctx.effect(() => ctx.webServer.register({
      kind: "prefix", path: BRIDGE, auth: "required",
      async handler(req, res, peer) {
        if (!panelRequest(req, peer, desktopBoot) || req.method !== "GET" ||
            req.url !== BRIDGE + "/state" || req.headers.origin || req.headers["sec-fetch-site"] ||
            req.headers["x-yunxi-panel"] !== "visible") {
          writeJson(res, 403, { error: "visible history panel required" })
          return
        }
        view ??= readHistory()
        writeJson(res, 200, await view)
      },
    }))
    return
  }
  let desktopReady = false
  let supportsNotice = false
  let preparing = false
  let pendingHistory = []
  let displayEnds = []
  const position = workPosition(appendLog)
  // The local companion owns the conversation. A pause affects unsolicited
  // delivery only, never the Worker's input, approval, or durable receipt.
  let listening = false
  function takeFloor(event) {
    if (!reviewEnabled || typeof event.listening !== "boolean") return
    if (event.listening && !listening) lane.invalidate()
    listening = event.listening
  }
  const reviews = memoryChannel({ isolated: Boolean(isolatedMemory) })
  let isolatedToken = null
  let measurement = null

  async function isolatedTurn(payload) {
    state.busy = true
    measurement = null
    try {
      const result = await isolatedMemory.request(payload)
      if (!result.ok) {
        measurement = {degraded:true,route:'error',ms:result.ms,calls:result.calls}
        reviews.reset()
        appendLog("[degraded] isolated memory request failed")
        notice("隔离记忆请求未获确认。")
        return false
      }
      measurement = {route:result.route, ms:result.ms, calls:result.calls, used:result.used,
        candidates:result.candidates, rank_ms:result.rank_ms, degraded:result.degraded,
        steps:result.steps}
      if (result.pending !== null) {
        if (payload.op !== "chat") throw Error("unexpected approval offer")
        const ticket = reviews.begin()
        if (!reviews.offer(memoryReview(result.pending, ticket))) throw Error("invalid confirmation card")
        isolatedToken = result.pending.token
      }
      if (result.reply) state.messages.push({ id: nextId("assistant"), role: "assistant", text: result.reply })
      return true
    } catch {
      reviews.reset()
      isolatedToken = null
      appendLog("[degraded] isolated memory reply could not be verified")
      notice("隔离记忆后端返回的确认无法核实。")
      return false
    } finally {
      state.busy = false
    }
  }
  // The bridge can outlive the DSH parent. Never send that parent's
  // work bubbles or live task metadata with another root's response.
  const workRows = new WeakSet()
  // Desktop utility rows share lifetime and access with this root, never with
  // private memory or the record worker's follow-up context.
  const utilityRows = new WeakSet()
  // Local clock replies, like DSH work, never enter chat-server history.
  const localRow = row => workRows.has(row) || utilityRows.has(row)
  const localReply = (role,text) => {
    const row = { id:nextId(role), role, text }
    workRows.add(row)
    utilityRows.add(row)
    state.messages.push(row)
  }
  const computerOwner = () => Boolean(desktopBoot && state.connected && child &&
    process.env.YUNXI_DESKTOP_LAUNCH===desktopBoot && process.env.YUNXI_BOT_HOME===dataDir &&
    lane.health().bound && !lane.health().storageError)
  const computer = computerDesk({ctx,home:()=>dataDir,valid:computerOwner,emit:localReply,log:appendLog,defer:true})
  let checking = false
  const preferenceHint = () => desktopBoot && state.connected && !listening && !preparing
    && !state.busy && !state.streaming && !reviews.current() && lane.health().bound
    ? reviews.suggested(state.messages.at(-1)) : null
  const snapshot = (offer = null) => {
    const show = lane.health().bound
    const card = desktopBoot && show ? computer.view() : null
    const messages=state.messages.filter((m) => show || !workRows.has(m)).map((m) => ({ ...m }))
    if(show && offer)messages.push(...offer.rows)
    if (!show) {
      lane.invalidate()
      if (recovery) recovery.restoreView = null
    }
    return {
      listening: state.connected && listening,
      memoryReview: reviews.current(),
      ...(desktopBoot && show ? {computer:card} : {}),
      preferenceHint: offer ? null : preferenceHint(),
      desktopPreview: Boolean(desktopBoot),
      openAI: cloud,
      pendingDraft: drafts.active(),
      isolatedMemory: Boolean(isolatedMemory),
      ...(isolatedMemory ? {measurement} : {}),
      identityLoaded: Boolean(desktopBoot && state.connected && !isolatedMemory),
      preparing: Boolean(desktopBoot && state.connected && preparing),
      previousWork: position.place(lane.previousWork()),
      ...(desktopBoot && show ? { workNotice: lane.systemNotice.view() } : {}),
      sheetId: desktopBoot && show ? lane.sheetId() : null,
      connected: state.connected && (!isolatedMemory || isolatedMemory.available),
      localPreview: process.env.YUNXI_LOCAL_PREVIEW === "1",
      status: isolatedMemory && !isolatedMemory.available ? "隔离记忆后端已断开" : state.status,
      effort: state.effort,
      busy: state.busy,
      streaming: state.streaming,
      route: state.route,
      worker: show && state.worker ? { ...state.worker } : null,
      messages,
      ...(show && offer ? {workOffer:offer.id} : {}),
    }
  }
  const notice = (text) => {
    state.messages.push({ id: nextId("notice"), role: "notice", text: String(text) })
  }

  if (process.env.YUNXI_LOCAL_PREVIEW === "1") startPreviewParent(ctx)
  const nativeEnabled = process.env.YUNXI_LOCAL_PREVIEW === "1" && process.env.YUNXI_CALENDAR_READ === "1"
  const calendar = calendarClient((payload) => writeChat(payload))
  const lane = workLane(ctx, {
    listening: () => listening,
    computerProgress: () => desktopBoot ? computer.progress() : "",
    isWorkRow: (row) => workRows.has(row) && !utilityRows.has(row),
    nativeRead: nativeEnabled ? calendar.read : null,
    desktop: Boolean(desktopBoot),
    noticeAvailable: () => supportsNotice && !preparing && !reviews.current(),
    submitNotice: (v) => writeChat(v),
    state,
    home: () => dataDir,
    emit: (role, text, scoped = true, id = nextId(role)) => {
      const row = { id, role, text }
      if (role !== "notice") (scoped ? workRows : utilityRows).add(row)
      state.messages.push(row)
    },
    log: appendLog,
  })

  const writeChat = (object) => {
    if (!child || !child.stdin || child.stdin.destroyed) {
      notice(cloud?"云端聊天还没连上，请重试。":"聊天后端还没连上。请点「重试」，或确认「启动云熙聊天」已经拉起了本机模型。")
      return false
    }
    try {
      child.stdin.write(`${JSON.stringify(object)}\n`)
      return true
    } catch (error) {
      notice(`无法写入聊天后端：${error.message}`)
      return false
    }
  }

  const drafts = failedChat(session => cloud && state.connected && child && !preparing &&
    session === conversation?.id && sameOwner() && !state.busy && !state.streaming &&
    !reviews.current() && !computer.view(), writeChat)
  const checkins = checkinGate(writeChat)
  let checkinWarning = false
  // Only reconnect a previously trusted desktop process. Never retry an
  // individual turn, a memory decision or a DSH activation.
  function cancelRetry() {
    clearTimeout(recovery?.timer)
    recovery = null
  }
  function sameOwner() {
    const health = lane.health()
    return health.bound && !health.storageError && process.env.YUNXI_BOT_HOME === dataDir &&
      process.env.YUNXI_OPENAI_LAUNCH === desktopBoot && process.env.YUNXI_DESKTOP_LAUNCH === desktopBoot
  }
  function sessionInfo(event) {
    if (!cloud || typeof event.session !== "string" || !/^chat-[a-zA-Z0-9_-]{1,59}$/.test(event.session) ||
        event.session.endsWith("-work") || typeof event.resumed !== "boolean" ||
        !Number.isSafeInteger(event.turns) || event.turns < 0) return null
    return {
      id: event.session, turns: event.turns,
      empty: !event.resumed && !event.turns && !pendingHistory.length,
    }
  }
  function refuseRecovery() {
    appendLog("[degraded] automatic reconnect could not verify conversation")
    stopChat()
    pendingHistory = []
    state.connected = false
    state.status = "会话未核实"
    notice("没能核对原会话，我已停止自动重连。请检查工作区后重试。")
  }
  function scheduleRecovery(interrupted, restoreView) {
    if (!conversation || !sameOwner() || performance.now() - lastRetry < 60000) return false
    appendLog("[degraded] chat server exited, scheduling one reconnect")
    state.status = "连接中断，正在重连…"
    const rows = state.messages.filter(row => row.role !== "notice")
    const attempt = recovery = { ...conversation, interrupted, rows, restoreView }
    attempt.timer = setTimeout(() => {
      if (attempt !== recovery) return
      if (!sameOwner()) return refuseRecovery()
      lastRetry = performance.now()
      attempt.timer = null
      if (!startChat()) return cancelRetry()
      attempt.timer = setTimeout(() => {
        if (attempt === recovery) refuseRecovery()
      }, 15000)
      attempt.timer.unref?.()
    }, 1000)
    attempt.timer.unref?.()
    return true
  }
  const handleEvent = (event) => {
    const type = String(event.type ?? "")
    switch (type) {
      case "work_notice":
        if (desktopBoot && supportsNotice && state.connected) lane.systemNotice.receive(event)
        return
      case "checkin_ready":
        if (desktopBoot && state.connected) checkins.ready(event)
        return
      case "checkin_message":
        if (desktopBoot && state.connected) checkins.accept(event)
        return
      case "checkin_paused":
        if (desktopBoot && state.connected) checkins.paused(event)
        return
      case "checkin_error":
        if (desktopBoot) checkins.paused(event)
        if (desktopBoot && !checkinWarning) {
          checkinWarning = true
          appendLog("[degraded] private check-in could not be verified")
          notice("回访暂时无法核实。请重连后查看原会话。")
        }
        return
      case "failed_chat":
        drafts.receive(event)
        return
      case "memory_review":
        if (!reviewEnabled || !state.busy || state.streaming || !reviews.offer(event)) {
          appendLog("[degraded] unexpected review event")
          return
        }
        drafts.reset()
        state.busy = false
        break
      case "calendar_window":
        calendar.receive(event)
        return
      case "desktop_prefill":
        if (desktopBoot && state.connected) {
          preparing = event.preparing === true
          if (event.degraded === true) {
            appendLog("[degraded] local context preparation unavailable")
            notice("本机没有提前载入聊天背景，第一句可能会慢一点。")
          } else if (event.degraded === false) {
            appendLog("[desktop] local context prepared")
          }
        }
        return
      case "ready": {
        preparing = false
        // The old server also speaks this protocol, but does not verify the identity files.
        if (desktopBoot && (event.identityLoaded !== true || cloud !== (event.openAI === true))) {
          stopChat()
          pendingHistory = []
          state.connected = false
          state.status = "人格资料未就绪"
          notice("未能核实桌面人格。请检查本机资料和后端版本后重试。")
          return
        }
        const current = sessionInfo(event)
        const attempt = recovery
        // A never-used session has no file to resume. In that case both
        // sides must be empty; never import a different stored conversation.
        if (attempt && (!current || !sameOwner() ||
            !(event.resumed && current.id === attempt.id && current.turns >= attempt.turns ||
              attempt.empty && !attempt.interrupted && current.empty))) return refuseRecovery()
        cancelRetry()
        conversation = current
        drafts.ready(event, current?.id)
        supportsNotice = Boolean(desktopBoot && event.workNotice === true)
        listening = false
        takeFloor(event)
        checkins.bind(desktopBoot ? event.session : null)
        checkinWarning = false
        state.connected = true
        // Keep the ordering of verified DSH bubbles when the backend confirms
        // the same chat rows. An interrupted last user message may not be saved.
        if (attempt) {
          const chats = attempt.rows.filter(row => !localRow(row))
          if (attempt.interrupted && chats.length === pendingHistory.length + 1 && chats.at(-1).role === "user")
            chats.pop()
          if (chats.length === pendingHistory.length && chats.every((row, i) =>
              row.role === pendingHistory[i].role && row.text === pendingHistory[i].text)) {
            // A display request is narrower than reconnecting the chat.
            // Require an intact replay and explicit permission to speak.
            if (attempt.restoreView && event.listening === false && verifiedOffsets(chats, displayEnds))
              attempt.restoreView()
            const accepted = new Set(chats)
            pendingHistory = attempt.rows.filter(row => accepted.has(row) || localRow(row))
          }
        }
        state.messages.push(...pendingHistory)
        if (cloud && event.draftUnavailable)
          notice("上次中断的聊天未能核实，未取回草稿。")
        pendingHistory = []
        state.status = "在线"
        state.busy = false
        state.streaming = false
        streamingId = null
        lane.restore()
        if (desktopBoot) {
          const privateRows = state.messages.filter(m => m.role !== "notice" && !localRow(m))
          position.bind(dataDir,event.session,lane.displayKey(),privateRows,displayEnds,state.messages)
          displayEnds=[]
        }
        if (attempt) {
          appendLog("[bridge] recovered verified conversation")
          if (attempt.interrupted) notice("已重新连接。刚才的回复或确认可能中断了，我没有自动重发。")
        }
        break
      }
      case "history": {
        const rows = Array.isArray(event.messages) ? event.messages : []
        if (desktopBoot && !state.connected) displayEnds = event.displayEnds
        for (const row of rows) {
          if (!row || typeof row !== "object") continue
          const target = desktopBoot && !state.connected ? pendingHistory : state.messages
          target.push({
            id: desktopBoot && typeof row.checkin === "string" && /^panel-chat-[A-Za-z0-9_-]{1,80}$/.test(row.checkin)
              ? row.checkin : nextId("history"),
            role: row.role === "user" ? "user" : "assistant",
            text: String(row.text ?? ""),
          })
        }
        break
      }
      case "effort": {
        const value = String(event.value ?? "auto")
        if (value === "auto" || value === "on" || value === "off") state.effort = value
        break
      }
      case "route": {
        state.route = {
          mode: String(event.mode ?? "chat"),
          model: String(event.model ?? ""),
          thinking: Boolean(event.thinking),
          local: Boolean(event.local),
          tools: Boolean(event.tools),
          agent: String(event.agent ?? ""),
          adapter: String(event.adapter ?? ""),
          classified: String(event.classified ?? ""),
        }
        break
      }
      case "delta": {
        const chunk = String(event.text ?? "")
        if (!chunk) break
        if (!streamingId) {
          streamingId = nextId("assistant")
          state.messages.push({ id: streamingId, role: "assistant", text: chunk })
        } else {
          const current = state.messages.find((m) => m.id === streamingId)
          if (current) current.text += chunk
        }
        state.streaming = true
        state.busy = true
        break
      }
      case "reply": {
        drafts.reset()
        takeFloor(event)
        const hint = desktopBoot && state.busy && !event.degraded && !listening && event.text
          ? event.preferenceHint : null
        const text = String(event.text ?? "")
        const id = streamingId
        streamingId = null
        state.streaming = false
        state.busy = false
        if (id) {
          const current = state.messages.find((m) => m.id === id)
          if (current) current.text = text
          else if (text) state.messages.push({ id: nextId("assistant"), role: "assistant", text })
        } else if (text) {
          state.messages.push({ id: nextId("assistant"), role: "assistant", text })
        }
        reviews.finish(hint, state.messages.at(-1))
        break
      }
      case "error": {
        if (cloud && state.busy) drafts.failed(event, conversation?.id)
        if(cloud&&event.degraded)appendLog("[degraded] OpenAI reply unavailable")
        reviews.reset()
        // An interrupted preview must never sit beside a failure as a verified answer.
        if (desktopBoot && streamingId) state.messages = state.messages.filter(m => m.id !== streamingId)
        state.busy = false
        state.streaming = false
        streamingId = null
        notice(String(event.message ?? "这一轮没有成功。"))
        break
      }
      case "opened":
        takeFloor(event)
        break
      case "session": {
        drafts.reset()
        conversation = null
        listening = false
        reviews.reset()
        // 云熙主模式当前是一封长对话；若后端切换 session，就当作新对话处理。
        lane.invalidate()
        state.messages = []
        state.busy = false
        state.streaming = false
        streamingId = null
        state.status = "在线"
        break
      }
      default:
        break
    }
    lane.flush()
  }

  const flushStdout = () => {
    let newline = stdoutBuffer.indexOf("\n")
    while (newline !== -1) {
      const line = stdoutBuffer.slice(0, newline).trim()
      stdoutBuffer = stdoutBuffer.slice(newline + 1)
      if (line) {
        try {
          handleEvent(JSON.parse(line))
          if (!child) return
        } catch (error) {
          appendLog("[degraded] invalid backend event")
        }
      }
      newline = stdoutBuffer.indexOf("\n")
    }
  }

  const startChat = () => {
    if (started) return true
    if (isolatedMemory) {
      dataDir = isolatedMemory.home
      logPath = path.join(dataDir, "logs", "dsh-yunxi-bridge.log")
      started = true
      state.connected = true
      state.status = "在线 · 隔离记忆实验"
      lane.restore()
      return true
    }
    if (recovery?.timer) return false
    if (!repoRoot) repoRoot = findRepoRoot()
    if (!repoRoot) {
      state.status = "离线"
      state.connected = false
      notice("找不到 YunXi-Bot 项目目录。请设置 YUNXI_REPO_ROOT 或确认 YunXi 仓库位置。")
      return false
    }
    const bin = reviewEnabled ? previewBackend(repoRoot)
      : nativeEnabled ? path.join(repoRoot, "data", "acceptance", "yunxi-calendar-build", "release", "yunxi-bot")
      : path.join(repoRoot, "target", "release", "yunxi-bot")
    if (!fs.existsSync(bin)) {
      state.status = "离线"
      state.connected = false
      notice(desktopBoot ? "未找到桌面陪伴后端，请先按插件说明构建。" : reviewEnabled ? "未找到本机记忆版后端，请先按插件说明构建。" : nativeEnabled?"没有日历版聊天后端，这次没有读取日历。请先按插件说明构建。":`找不到聊天后端：${bin}。请先 cargo build --release。`)
      return false
    }
    dataDir = process.env.YUNXI_BOT_HOME || path.join(repoRoot, "data")
    logPath = path.join(dataDir, "logs", "dsh-yunxi-bridge.log")

    pendingHistory = []
    displayEnds = []
    stdoutBuffer = ""
    stderrBuffer = ""
    streamingId = null
    lane.invalidate()
    state.messages = []
    state.route = null
    state.busy = false
    state.streaming = false
    state.connected = false
    state.status = "正在唤醒云熙…"
    conversation = null

    let c
    try {
      const args = ["chat-server", "--resume", "--chat-only"]
      if (nativeEnabled) args.push("--calendar-read")
      if (reviewEnabled) args.push("--local-review")
      const backendEnv = { ...process.env, YUNXI_BOT_HOME: dataDir }
      if (desktopBoot) {
        args.push("--desktop-identity")
        delete backendEnv.YUNXI_WORKER_TICKET
        delete backendEnv.YUNXI_WORK_RECEIPT_OWNER
        if (process.env.YUNXI_DSH_PARENT)
          backendEnv.YUNXI_WORK_RECEIPT_OWNER = digest(process.env.YUNXI_DSH_PARENT)
        if(cloud) args.push("--desktop-openai")
        const embed = process.env.YUNXI_DESKTOP_EMBED_PORT ?? ""
        // Do not inherit an unrelated localhost endpoint or start a shared encoder.
        backendEnv.YUNXI_BOT_EMBEDDING_ENDPOINT = ""
        if (/^[1-9][0-9]{3,4}$/.test(embed) && Number(embed) >= 1024 && Number(embed) <= 65535) {
          backendEnv.YUNXI_BOT_EMBEDDING_ENDPOINT = "http://127.0.0.1:" + embed + "/embed"
        } else {
          appendLog("[degraded] dedicated memory encoder unavailable")
          notice("本机语义检索未就绪，记忆查找会用关键词。")
        }
        // Only the local launcher selects a port. No URL is taken from a chat request.
        const port = process.env.YUNXI_DESKTOP_GATE_PORT ?? ""
        if (/^[1-9][0-9]{3,4}$/.test(port) && Number(port) >= 1024 && Number(port) <= 65535) {
          args.push("--endpoint", "http://127.0.0.1:" + port + "/decide")
        } else {
          appendLog("[degraded] dedicated recall classifier unavailable, using local default")
          notice("独立记忆判断服务未就绪，将尝试默认本机服务。服务不可用时按关键词查找。")
        }
      }
      c = spawn(bin, args, {
        cwd: repoRoot,
        env: backendEnv,
        stdio: ["pipe", "pipe", "pipe"],
      })
    } catch (error) {
      state.status = "离线"
      notice(`启动聊天后端失败：${error.message}`)
      return false
    }
    child = c
    started = true
    appendLog(`[bridge] spawn chat-server pid=${c.pid ?? "?"}`)

    c.stdout.setEncoding("utf8")
    c.stdout.on("data", (chunk) => {
      if (child !== c) return
      stdoutBuffer += chunk
      flushStdout()
    })

    c.stdin.on("error", () => {
      if (child !== c) return
      state.connected = false
      state.busy = false
      state.streaming = false
      notice("消息管道已断开，发送结果未确认。请重新连接。")
    })

    c.stderr.setEncoding("utf8")
    c.stderr.on("data", (chunk) => {
      if (child !== c) return
      stderrBuffer += chunk
      let newline = stderrBuffer.indexOf("\n")
      while (newline !== -1) {
        const line = stderrBuffer.slice(0, newline).trimEnd()
        stderrBuffer = stderrBuffer.slice(newline + 1)
        if (line) appendLog("[chat-server] diagnostic received")
        newline = stderrBuffer.indexOf("\n")
      }
    })

    c.on("error", (error) => {
      appendLog("[bridge] child error")
      if (child !== c) return
      cancelRetry()
      reviews.reset()
      computer.stop()
      drafts.reset()
      child = null
      started = false
      state.connected = false
      state.busy = false
      state.streaming = false
      state.status = "离线"
      notice(`聊天后端出错：${error.message}`)
    })

    c.on("exit", (code, signal) => {
      appendLog(`[bridge] child exit code=${code} signal=${signal}`)
      if (child !== c) return
      const wasConnected = state.connected
      const interrupted = Boolean(state.busy || state.streaming || reviews.current())
      const restoreView = wasConnected && !interrupted && !listening ? lane.captureView() : null
      if (desktopBoot && streamingId) state.messages = state.messages.filter(m => m.id !== streamingId)
      cancelRetry()
      calendar.cancel()
      reviews.reset()
      checkins.bind(null)
      lane.invalidate()
      computer.stop()
      drafts.reset()
      child = null
      started = false
      state.connected = false
      state.busy = false
      state.streaming = false
      streamingId = null
      pendingHistory = []
      state.status = desktopBoot && !wasConnected ? "人格资料未就绪" : "连接中断"
      if (desktopBoot && !wasConnected) notice(cloud?"云端版未就绪。请检查启动器和人格资料后重试。":"本机陪伴后端未就绪。请检查人格、画像和本机模型后重试。")
      if (wasConnected && !scheduleRecovery(interrupted, restoreView)) notice("连接中断了。点「重试」重新连接云熙。")
    })

    return true
  }

  const stopChat = () => {
    if (isolatedMemory) {
      isolatedToken = null
      isolatedMemory.close()
    }
    drafts.reset()
    checkins.bind(null)
    computer.stop()
    cancelRetry()
    conversation = null
    reviews.reset()
    calendar.cancel()
    const c = child
    child = null
    started = false
    if (c) {
      try {
        c.stdin?.end()
      } catch {
        // ignore
      }
      try {
        c.kill("SIGTERM")
      } catch {
        // ignore
      }
    }
  }

  const restartChat = () => {
    if (cloud && (recovery || state.connected)) return
    stopChat()
    state.status = "正在唤醒云熙…"
    state.connected = false
    state.busy = false
    state.streaming = false
    lane.invalidate()
    state.messages = []
    state.route = null
    streamingId = null
    return startChat()
  }

  const send = async (raw, key, expectedWorkId, attachment, revisionId, choiceId, sheetId, gapRetryId, foreground) => {
    const reject = (reason) => ({ ...snapshot(), accepted: false, reason })
    if (drafts.duplicate(key)) return reject("这条聊天已受理，请核对消息。")
    if (reviews.current()) return reject("请先处理当前确认卡。")
    if (typeof raw !== "string") return reject("没有收到文本。")
    if (attachment !== undefined) {
      if (!desktopBoot || typeof attachment?.name !== "string" || !key) return reject("请重新选择工作文件。")
      if (/\.ics$/i.test(attachment.name)) {
        if (!foreground || state.busy || state.streaming || preparing || raw.trim().startsWith("/"))
          return reject("请在就绪的桌面窗口输入查空档的日期、时段和时长。")
      } else if (/\.json$/i.test(attachment.name)) {
        const request = tableRequest(raw)
        if (!request?.tokens || request.name !== attachment.name)
          return reject(request?.error || "请在问题中保留所选清单的全名，只填写数值统计要求。")
      } else if (/\.eml$/i.test(attachment.name)) {
        if (raw !== "分析《" + attachment.name + "》并拟回复草稿")
          return reject("请重新选择要核对的邮件。没有发送邮件。")
      } else if (raw !== "把《"+attachment.name+"》整理成待办清单") return reject("请重新选择要整理的纪要。")
    }
    const prefix = /^\/(work|task|chat)\b\s*/i.exec(raw.trim())
    const text = raw.trim().slice(prefix?.[0].length || 0).trim()
    if (!text) return reject("还没有可以发送的内容。")
    if (!started) startChat()
    if (!state.connected || (isolatedMemory && !isolatedMemory.available))
      return reject("云熙还没连上。这条没有发送。")

    checkins.poll(false)
    // A reference, a quoted sentence or a negation is not an instruction.
    if (prefix?.[1].toLowerCase() !== "chat") {
      const imperative = /^(?:云熙[，, ]*)?(?:麻烦|请)?(?:你)?(?:再|接着|继续)?(?:帮我|给我|帮忙|替我)?(?:再|重新)?(?:查|搜|核对|找一下|看一下|看看|数一下|读一下)/
      const workObject = /\.json\b|清单|库存|物料表|物品表|网页|浏览器|日历|天气|文件夹|屏幕|邮件|应用|桌面|账号|项目|航班|日程|资料|新闻|快递|订单/i
      const operation = /^(?:云熙[，, ]*)?(?:麻烦|请)?(?:你)?(?:帮我|给我|帮忙|替我)?(?:打开|安装|运行命令|执行命令|发邮件|发送消息|删除文件|改一下代码|截个图|设置提醒|下载|操作电脑)/
      const requestsWork = operation.test(text) || (imperative.test(text) && workObject.test(text))
      const mode = prefix ? "explicit" : requestsWork ? "work" : "chat"
      const decision = lane.handle(text, mode, key, expectedWorkId, attachment, revisionId, choiceId, sheetId, gapRetryId, foreground)
      if (decision) {
        if (decision.finishQuiet) {
          const result = decision.finishQuiet(await checkins.pause())
          if (!result.accepted) appendLog("[degraded] joint quiet request not confirmed")
          return { ...snapshot(), ...result }
        }
        if (desktopBoot && decision.accepted && !decision.replayed) checkins.activity()
        return { ...snapshot(), ...decision }
      }
    }
    if (attachment !== undefined) return reject("没有成功接收工作文件。")
    if (state.busy) return reject("我还在回上一句。这条没有发送。")
    if (isolatedMemory) {
      state.messages.push({ id: nextId("user"), role: "user", text })
      state.route = null
      const ok = await isolatedTurn({ op: "chat", text })
      return { ...snapshot(), accepted: true, ...(ok ? {} : { degraded: true }) }
    }
    const payload = { type: "chat", text }
    if (reviewEnabled) payload.memoryTicket = reviews.begin()
    if (!writeChat(payload)) {
      reviews.reset()
      return reject("没连上聊天后端。这条没有发送。")
    }
    if (cloud) drafts.begin(payload.memoryTicket, key)
    if (conversation) conversation.empty = false
    state.messages.push({ id: nextId("user"), role: "user", text })
    state.route = null
    state.busy = true
    state.streaming = false
    streamingId = null
    return { ...snapshot(), accepted: true }
  }

  async function desktopComputer(body,visible) {
    const reject = reason=>({...snapshot(),accepted:false,reason})
    if(typeof body.text!=="string") return null
    if (/^\/chat\b/i.test(body.text.trim())) return null
    const text=body.text.trim().replace(/^\/(?:work|task)\b\s*/i,"")
    const spec=computerRequest(text)
    const recall=/^(?:云熙[，, ]*)?(?:刚才|上次|之前|这次|那个|这个)?的?电脑操作(?:的)?(?:进度|结果|状态|怎么样了|办完了|完成了|结束了|成功了|执行了)(?:怎么样了?|呢|吗|没)?[？?。]*$/.test(text)
    const explicit=/^(?:请|帮我)?(?:取消|停止|停下|停掉)(?:刚才|这次|这个|当前)?的?电脑操作[吧。！!]*$/.test(text)
    const broad=cancelWork.test(text) && !/(?:查询|查找|派工)/.test(text)
    const card=broad || explicit ? computer.view() : null
    // A delayed stop must never migrate between the two workers, or to
    // a second action with the same visible name.
    const cancel=explicit || (broad && (card || body.computerTicket!=null))
    if(!spec && !cancel && !recall) return null
    if(!visible || !computerOwner() || body.attachment!==undefined || body.preferenceHint!==undefined ||
       (!cancel && (state.busy || state.streaming || preparing || reviews.current() || checking)))
      return reject("请等云熙桌面就绪后再试。")
    if(cancel) {
      if(!card || card.ticket!==body.computerTicket)
        return reject("电脑操作已变化，没有取消任何任务。请核对当前确认卡。")
      if(!explicit && (state.worker?.workId || body.workId))
        return reject("同时涉及两件事。请说「取消查询」或「取消电脑操作」，这次都没停。")
      if(!computer.decide({ticket:body.computerTicket,decision:"deny"}))
        return reject("电脑操作状态已变化，请核对当前进度。")
    } else if(recall) {
      localReply("user",text)
      localReply("assistant",computer.recall(/进度|状态/.test(text)))
    } else if(spec.kind==="permissions") {
      const owner=child
      checking=true
      try {
        const result=await systemReport(ctx)
        if(owner!==child || !computerOwner() || reviews.current() || state.busy || state.streaming)
          return reject("窗口状态已变化，请重新检查。")
        if(result.degraded) appendLog("[degraded] DSH computer permission status unavailable")
        localReply("user",body.text.trim())
        localReply("assistant",result.text)
      } finally { checking=false }
    } else {
      if(!computer.request(spec,body.requestId)) return reject("请先核对确认卡或问「电脑操作结果呢」。本次没有发起新操作。")
      localReply("user",body.text.trim())
    }
    checkins.activity()
    return {...snapshot(),accepted:true}
  }

  const handleRequest = async (req, res, peer) => {
    try {
      const url = new URL(req.url ?? "/", "http://127.0.0.1")
      const sub = url.pathname.startsWith(BRIDGE) ? url.pathname.slice(BRIDGE.length) || "/" : "/"

      const origin = req.headers.origin
      if (!panelRequest(req, peer, desktopBoot)) {
        writeJson(res, 403, { error: "local panel required" })
        return
      }

      const visible = req.headers["x-yunxi-panel"] === "visible"
      const canReport = () => visible && req.headers["x-yunxi-work"] === "ready"
        && !reviews.current() && !preparing && state.connected && !state.busy && !state.streaming
        && (!desktopBoot || (!origin && !req.headers["sec-fetch-site"]))
      if (isolatedMemory && ![
        "GET /state", "POST /send", "POST /memory-decision", "POST /work-displayed",
      ].includes(req.method + " " + sub)) {
        writeJson(res, 404, { error: "route disabled in the isolated panel" })
        return
      }
      if (req.method === "GET" && sub === "/computer-state") {
        if(!desktopBoot || origin || req.headers["sec-fetch-site"]) {
          writeJson(res,403,{error:"desktop required"})
          return
        }
        writeJson(res,200,{sessionId:computer.view()?.sessionId ?? null})
        return
      }
      if (req.method === "POST" && sub === "/computer-decision") {
        const choice = await readJson(req,{desktop:true,peer})
        const accepted = Boolean(desktopBoot && choice && (choice.decision==="deny" ||
          (!reviews.current() && !preparing && !state.busy && !state.streaming)) && computer.decide(choice))
        writeJson(res,200,{...snapshot(),accepted})
        return
      }
      if (req.method === "POST" && sub === "/work-notice") {
        const choice = await readJson(req, { desktop: true, peer })
        const accepted = Boolean(desktopBoot && choice && lane.systemNotice.decide(choice))
        writeJson(res, 200, { ...snapshot(), accepted })
        return
      }
      if (req.method === "POST" && sub === "/checklist") {
        const body = await readJson(req)
        const view = desktopBoot && visible && !origin && !req.headers["sec-fetch-site"] && !reviews.current()
          && body && typeof body.id === "string" && Object.keys(body).length === 1 && lane.openSheet(body.id)
        writeJson(res,200,view || {error:"清单已经变动或不可用。请重新指定纪要核对。"})
        return
      }
      if (req.method === "POST" && sub === "/work-displayed") {
        const body=await readJson(req)
        const accepted=Boolean(canReport() && body && typeof body.id==="string" && Object.keys(body).length===1 && lane.displayed(body.id))
        if (desktopBoot && accepted) position.confirmed(dataDir,lane.displayKey(),body.id)
        writeJson(res,200,{...snapshot(),accepted})
        return
      }
      if (req.method === "GET" && sub === "/state") {
        statePollCount += 1
        if (String(req.headers["user-agent"] ?? "").includes("Mozilla")) clientPollCount += 1
        if (!bootAttempted) {
          bootAttempted = true
          startChat()
        }
        if (!firstStatePollLogged) {
          firstStatePollLogged = true
          appendLog("[bridge] first state poll")
        }
        const offer = state.connected ? lane.flush(canReport()) : null
        if (desktopBoot && !origin && !req.headers["sec-fetch-site"] && !offer &&
            (visible || req.headers["x-yunxi-panel"] === "hidden") &&
            !req.headers["x-yunxi-work"] && req.headers["x-yunxi-alert"] === "background")
          lane.systemNotice.poll(true)
        if (desktopBoot) {
          const spoke = computer.flush(!offer && !listening && !lane.reportsPaused() && canReport())
          const row = checkins.poll(!spoke && !listening && visible && req.headers["x-yunxi-checkin"] === "idle"
            && !origin && !req.headers["sec-fetch-site"] && state.connected && !state.busy
            && !state.streaming && !reviews.current() && !offer && lane.canCheckIn())
          if (row && !state.messages.some(m => m.id === row.id)) state.messages.push(row)
        }
        if (desktopBoot && !desktopReady && state.connected && /^[a-f0-9-]{36}$/.test(desktopBoot)) {
          const health = lane.health()
          if (health.bound && health.readerReady && !health.storageError && clientPollCount > 0) {
            appendLog("[desktop] ready " + desktopBoot)
            desktopReady = true
          }
        }
        writeJson(res, 200, snapshot(offer))
        return
      }

      if (req.method === "GET" && sub === "/debug") {
        const health = lane.health()
        writeJson(res, 200, {
          statePollCount,
          clientPollCount,
          firstStatePollLogged,
          bootAttempted,
          workerStatus: health.bound ? state.worker?.status ?? null : null,
          ...health,
        })
        return
      }

      if (req.method === "POST" && sub === "/draft") {
        const body = await readJson(req)
        const allowed = cloud && visible && !origin && !req.headers["sec-fetch-site"] &&
          body && Object.keys(body).length === 1 && typeof body.id === "string"
        writeJson(res, 200, allowed ? await drafts.read(body.id) : {})
        return
      }
      if (req.method === "POST" && sub === "/send") {
        const body = await readJson(req)
        if (drafts.duplicate(body.requestId)) {
          writeJson(res, 200, { ...snapshot(), accepted: false, reason: "这条聊天已受理，请核对消息。" })
          return
        }
        if (checkins.pausing()) {
          writeJson(res, 200, { ...snapshot(), accepted: false, reason: "还在确认暂停回访，请稍后再发。" })
          return
        }
        if (!started) startChat()
        if (Object.hasOwn(body,"preferenceHint")) {
          if (!visible || origin || req.headers["sec-fetch-site"] || Object.keys(body).length !== 2
            || body.text !== "记住这条" || !body.preferenceHint || body.preferenceHint !== preferenceHint()) {
            writeJson(res,200,{...snapshot(),accepted:false,reason:"这条提示已失效。可以直接告诉我想记住的内容。"})
            return
          }
          reviews.reset()
        }
        if (body.attachment !== undefined && (!desktopBoot || !visible || origin || req.headers["sec-fetch-site"])) {
          writeJson(res,200,{...snapshot(),accepted:false,reason:"请从云熙桌面版选择工作文件。"})
          return
        }
        if (desktopBoot && !isolatedMemory) {
          const local = await desktopComputer(body,visible && !origin && !req.headers["sec-fetch-site"])
          if (local) {
            writeJson(res,200,local)
            return
          }
        }
        const foreground = desktopBoot && visible && !origin && !req.headers["sec-fetch-site"]
        writeJson(res, 200, await send(body.text, body.requestId, body.workId, body.attachment, body.revisionId,
          body.choiceId, foreground ? body.sheetId : null, foreground ? body.gapRetryId : null, foreground))
        return
      }

      if (req.method === "POST" && sub === "/memory-decision") {
        const response = await readJson(req, {desktop:Boolean(desktopBoot), peer})
        if (isolatedMemory) {
          const choice = !state.busy && state.connected && isolatedMemory.available && isolatedToken && reviews.take(response)
          if (!choice) {
            writeJson(res, 200, { ...snapshot(), accepted: false, reason: "确认无效或已过期，请重新核对。" })
            return
          }
          const token = isolatedToken
          isolatedToken = null
          const accepted = await isolatedTurn({ op: choice.decision, token })
          writeJson(res, 200, { ...snapshot(), accepted, ...(accepted ? {} : { degraded: true }) })
          return
        }
        const choice = reviewEnabled && !state.busy && state.connected && reviews.take(response)
        if (!choice || !writeChat(choice)) {
          writeJson(res, 200, { ...snapshot(), accepted: false, reason: "确认无效或已过期，请重新核对。" })
          return
        }
        state.busy = true
        writeJson(res, 200, { ...snapshot(), accepted: true })
        return
      }

      if (req.method === "POST" && sub === "/effort") {
        const body = await readJson(req)
        const value = String(body.value ?? "auto")
        if (value === "auto" || value === "on" || value === "off") {
          state.effort = value
          writeChat({ type: "effort", value })
        }
        writeJson(res, 200, snapshot())
        return
      }

      if (req.method === "POST" && sub === "/restart") {
        restartChat()
        writeJson(res, 200, snapshot())
        return
      }

      writeJson(res, 404, { error: "not found" })
    } catch (error) {
      appendLog("[bridge] request error")
      try {
        if (!res.headersSent) writeJson(res, 500, { error: "bridge request failed" })
        else res.end()
      } catch {
        // ignore
      }
    }
  }

  ctx.effect(() => {
    const disposeRoute = ctx.webServer.register({
      kind: "prefix",
      path: BRIDGE,
      auth: desktopBoot ? "required" : "anonymous",
      handler: handleRequest,
    })
    return () => {
      try {
        disposeRoute()
      } catch {
        // ignore
      }
      stopChat()
      lane.stop()
    }
  })
}
