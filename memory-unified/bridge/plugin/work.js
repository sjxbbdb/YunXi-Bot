import { cloudAgentOptions } from "./local/parent.js"
import { tableRequest } from "./table-query.js"
import { makeTable, shareTable } from "./table.js"
import { noteBrief } from "./document-brief.js"
import { sheetRules } from "./checklist.js"
import { mailSend, mailIntent, linkRequest, draftFollowup } from "./mail.js"
import { itemField, itemView, verifiedMailView, sheetEdit, documentRequest, makeDocument, documentDelivery, bindDocument, verifiedSheetView, shareDocument } from "./document.js"
import fs from "node:fs"
import path from "node:path"
import { randomUUID } from "node:crypto"
import { grantRead, registerReader } from "./reader.js"
import { makeLookup, interpret, followup, otherListRow, stillMatches, summary } from "./receipts.js"
import { chosenInterval, copyRecheck, exactInterval, selectedSlot, availabilityEdit, availabilityRequest, availabilityChoice, availabilitySummary, outdated } from "./availability.js"
import { makeAgenda, fileAgenda, retryAvailability, gapRetryRequest } from "./agenda.js"
import { answerClock, calendarRequest, reminderLabel, reminderTime } from "./local-time.js"
import { choiceText, historyQuestion, retrospective } from "./work-history.js"
import { listTurn } from "./list-turn.js"
import { workNotice, newNotice } from "./work-notice.js"
import { workDelivery, reminderDue } from "./work-delivery.js"
import { digest } from "./work-source.js"
import { workStatus, workStatusQuery } from "./work-status.js"
import { workStore } from "./work-store.js"

export function resolveParent(ctx) {
  try {
    return resolveLiveParent(ctx)
  } catch {
    return null
  }
}
function isRoot(agent) {
  const h = agent?.session?.header
  return (
    !!agent?.id &&
    h?.id === agent.id &&
    (h.delegationDepth ?? 0) === 0 &&
    h.parentSession == null &&
    h.origin !== "subagent"
  )
}
function resolveLiveParent(ctx) {
  const pinned = process.env.YUNXI_DSH_PARENT || process.env.DSH_SESSION_ID
  if (pinned) {
    const parent = ctx.agents.get(pinned)
    return parent?.id === pinned && isRoot(parent) ? parent : null
  }
  const roots = ctx.agents.list().filter(isRoot)
  if (roots.length !== 1) return null
  const [only] = roots
  return ctx.agents.get(only.id) === only ? only : null
}
const active = (s) => s === "running" || s === "cancelling"
const quiet =
  /^(?:今天|现在|暂时|先|等会儿|这会儿|工作)?(?:先)?(?:别|不要|不用)(?:打扰我|催我|提工作了?|告诉我结果|报进度|说工作了?|说结果)(?:了|等我问你)?[。！!，,~～]*$/
const resume =
  /^(?:好了|可以了|现在|那)?[，, ]*(?:可以|能)?(?:说结果了?|告诉我结果|汇报吧|说吧|说工作了|工作继续|看看结果)[。！!]*$/
export const cancel =
  /^(?:请|麻烦|帮我)?(?:取消|停掉|停止|终止|撤销)(?:刚才|刚刚|这个|这次|那项|这项|刚才那件|上一个|当前)?的?(?:工作|任务|查询|查找|操作|派工)(?:吧|了)?[。！!]*$/
const cancelAlert = /^(?:请|帮我)?(?:关掉|取消|撤销)(?:刚才的|这个|上次的|那条|那次|这条)?提醒[吧。！!]*$/
const cancelledResult = /^(?:之前|刚才|取消|刚才取消|上次取消)(?:的)?提醒的结果(?:呢|是什么|给我看看)[？?。]*$/
const alertStatus = /^(?:刚才|明天|上次)?(?:的)?提醒(?:设好了吗|是什么时候|是几点|还在吗|呢)[？?。]*$/
const rowCorrection =
  /^(?:我)?(?:说错了|搞错了|弄错了|改一下|纠正一下)[，, ]*(?:帮我|我要)?(?:查|看|是|应该是|换成)?(?:一下)?(第[0-9一二三四五六七八九十两]+[件项个行条])(?:吧|的)?[。！!]*$/
const changeRow = /^(?:请|麻烦)?(?:帮我)?(?:改查|改看|换成|改成|改为)(?:一下)?(第[0-9一二三四五六七八九十两]+[件项个行条])(?:吧)?[。！!]*$/
function retryHint(r) {
  const source = r.retryGap.source === "demo" ? "示例日程" : "共享日程"
  return "上次查的是「" + r.label.replace(/^共享日程/, source) + "」。可以说「重新查刚才的空档」。"
}
const changingLabel = "待改查 · "
const stopBudget = 15000
const stopHint = "已申请停止，还没收到后台确认。"
const interrupted = "上次查询中断了，结果还没确认。我没有自动重做。"
const storageHint = "任务记录读写异常，这次不能继续派工。"
const terminalUnknown = "没有收到明确的停止回执。是否已停止还没能确认。"
const reject = (reason) => ({ accepted: false, reason })
const accepted = { accepted: true }
const lookupChangedText = (f) =>
  f.kind === "document"
    ? "文档在核对期间变了，得重新查。"
    : f.kind === "agenda"
      ? "日程在核对期间变了，我先不报结果。"
      : "清单在核对期间变了，我先不报旧数字。"

// A durable receipt belongs to one trusted DSH root. The private transcript never enters this store.
export function workLane(
  ctx,
  { state, home, emit, log, nativeRead, desktop = false, noticeAvailable = () => false, submitNotice, computerProgress = () => "", isWorkRow = () => false, listening = () => false, timeout = 240000 },
) {
  let root,
    store,
    job,
    broken = false,
    closed = false,
    record,
    restored,
    restoredChoices,
    paused = false
  let proposal, draftBubble
  let readerReady = false
  const registered = Promise.resolve()
    .then(() => registerReader(ctx))
    .then((d) => {
      readerReady = true
      return d
    })
    .catch(() => {
      log("[degraded] reader preset unavailable")
      return null
    })
  // An unseen result may still be waiting for the agreed time. Its id is
  // only an edit target, never a running job or permission to cancel another.
  function editableResult() {
    if (!desktop || record?.status !== "done" || record.delivered || !record.workId ||
        record.lastSpoken || store?.focus !== undefined || record.reminder?.subject ||
        !(record.held || record.reminder)) return null
    const f = record.fact
    return f?.row || (f?.availability && !f.availability.exact && f.source !== "mac") ? f : null
  }
  // The index changes as jobs finish. The timestamp and verified fact are
  // identical in the delivered row and its archived representation.
  function reference(r) {
    return r?.status === "done" && r.delivered !== false ? digest(JSON.stringify([r.at, r.fact])) : null
  }
  function choiceId() {
    const focused = subject()
    const a = focused?.fact?.availability
    if (!record?.delivered || !record.workId || store?.focus === 0 || record.lastSpoken) return null
    const selection = a && !a.exact ? reference(focused) : null
    if (!selection && !store?.draft) return null
    return digest(JSON.stringify([record.workId, selection, store?.draft]))
  }
  // "Last choice" means the latest delivered choice across jobs, not a
  // history cursor. A newer non-file choice must never expose an older file.
  function lastChoice() {
    if (!desktop || !record?.delivered || record.held || broken) return
    return [record, ...store.earlier].find(r => r.status === "done" && r.fact?.availability?.choice)
  }
  function calendarChoice() {
    const r = lastChoice()
    if (r?.fact.source !== "ics" || !exactInterval(r.fact, Date.now()).recheck) return
    const { date, zone } = r.fact.window
    const slot = chosenInterval(r.fact)
    return { id: reference(r), label: date + " " + slot.label + "（" + zone + "）" }
  }
  function gapRetryId() {
    if (desktop && record?.retryGap && record.delivered && !record.lastSpoken &&
        !record.pendingReport && store?.focus === undefined && !job &&
        ["failed", "unknown", "unverified"].includes(record.status)) return record.workId
  }
  function display() {
    bindDocument(home(), record?.fact)
    bindDocument(home(), record?.lastSpoken?.fact)
    // On reload the pinned subject is a separate object from the archive.
    // Preview can happen while delivery is deferred, before verify() runs.
    bindDocument(home(), record?.reminder?.subject?.fact)
    for (const past of store?.earlier ?? []) bindDocument(home(), past.fact)
    state.worker = record ? {
      status: record.status, task: record.label, held: record.held,
      ...(active(record.status) ? { workId: record.workId } : {}),
      ...(gapRetryId() ? { gapRetryId: gapRetryId() } : {}),
      ...(choiceId() ? { choiceId: choiceId() } : {}),
      copyChoice: calendarChoice(),
      ...(editableResult() ? { revisionId: record.workId } : {}),
      ...(record.status === "unknown" && record.sheetPlan && record.delivered ? { retryId: record.workId } : {}),
    } : null
  }
  function save(value, key, begin = false, preserveFocus = false) {
    try {
      store.save(value, key, begin, preserveFocus)
    } catch {
      broken = true
      log("[degraded] work checkpoint unavailable")
      return false
    }
    record = value
    display()
    return true
  }
  function select(focus, choices, key) {
    try {
      store.select(focus, choices, key)
      display()
      return true
    } catch {
      broken = true
      log("[degraded] could not save work reference")
      return false
    }
  }
  function restore() {
    if (closed || broken || !home()) return
    const parent = resolveParent(ctx)
    if (!parent) return
    if (root && parent.id !== root) return
    if (!root) {
      try {
        store = workStore(home(), parent.id)
        root = parent.id
        record = store.current
        paused = store.quiet
        if (record && active(record.status)) {
          const { checkedSheet, sheetPlan, ...prior } = record
          let next = { ...prior, status: "unknown", reply: interrupted }
          if (prior.status === "cancelling" && prior.label.startsWith(changingLabel))
            next.reply = "上次改查时中断了。原查询是否停止还没确认，新查询没有发起。我没有自动重做。"
          // Never publish on recovery. Both the source and the exact final file must still verify.
          if (checkedSheet && stillMatches(home(), checkedSheet)) {
            next = { ...prior, status: "done", reply: summary(checkedSheet), fact: checkedSheet }
          } else if (sheetPlan && prior.status === "running") {
            next.sheetPlan = sheetPlan
            next.reply = "「" + sheetPlan.name + "」整理中断了，结果还没确认。我没有自动重做。" +
              "已记下要求：" + sheetRules(sheetPlan.sheet) + "。要继续，可以说「重新整理刚才的清单」。"
          }
          if (next.retryGap) next.reply += retryHint(next)
          if (!save(next)) throw Error()
        }
      } catch {
        broken = true
        log("[degraded] invalid checkpoint")
        emit("notice", storageHint)
        return
      }
    }
    // Do not append another message, re-deliver a reminder, or replay the worker.
    // Only an already delivered, validated fact from the same parent may be opened.
    restored = record?.delivered && !record.held && record.status === "done" &&
      record.fact && !record.lastSpoken && !record.reminder ? record : null
    restoredChoices = restored ? store?.choices : undefined
    display()
  }
  function previousWork() {
    if (!restored || record !== restored || closed || broken || !state.connected ||
        paused || !confirmSameRoot()) return null
    if (restoredChoices && store.choices === restoredChoices) {
      const entries = [record, ...store.earlier]
      if (listening() || restoredChoices.some((i) => entries[i].status !== "done")) return null
      return {
        at: entries[restoredChoices[0]].at,
        text: choiceText(entries, restoredChoices),
        choices: restoredChoices.length,
      }
    }
    if (store?.focus !== undefined) return null
    return { at: restored.at, text: restored.reply }
  }
  // A completed result may have waited through private conversation, a pause or a reboot.
  function beforeDelivery(value) {
    if (!value.fact || value.delivered) return value
    if (outdated(value.fact)) {
      const { fact, ...rest } = value
      return { ...rest, status: "unverified", reply: "候选时间已过或本机时钟变了，需要重新查空档。没有预约。" }
    }
    if (stillMatches(home(), value.fact)) return value
    const { fact, sheetItem, ...rest } = value
    return {
      ...rest,
      status: "unverified",
      reply: sheetItem ? "原纪要或这版清单已变化或不可用，没法核实约好的那条待办。请重新核对。" :
        value.kind === "document"
          ? "文档在等我回话时变了，需要重新核对。"
          : value.kind === "agenda"
            ? "日程在等我回话时变了，需要重新核对。"
            : "这份清单在等我回话时变动了。我先不报旧数字，得重新核对。",
    }
  }
  const delivery = workDelivery({
    current: () => record,
    listening,
    available: () =>
      !closed && !broken && state.connected && !state.busy && !state.streaming && confirmSameRoot(),
    verify: beforeDelivery,
    commit(next) {
      if (!save(next)) {
        emit("notice", storageHint)
        return false
      }
      paused = next.held
      return true
    },
    emit,
  })
  const systemNotice = workNotice({
    current: () => record?.reminder,
    available: () => desktop && !closed && !broken && state.connected && !state.busy && !state.streaming &&
      !listening() && confirmSameRoot() && noticeAvailable(),
    eligible: () => reminderDue(record) && delivery.canNotify(),
    replace: (system) => {
      if (closed || broken || !confirmSameRoot() || !record?.reminder || delivery.waiting) return false
      const next = { ...record, reminder: { ...record.reminder, system } }
      if (save(next, undefined, false, true)) return true
      emit("notice", storageHint)
      return false
    },
    submit: submitNotice,
    log,
  })
  // A time change is a new decision. Previously saved appointments never opt in.
  const noticeChoice = (subject) => desktop && noticeAvailable() && subject?.workId ? { system: newNotice(subject.workId) } : {}
  function flush(ready = false) {
    if (!store && !broken && state.connected) restore()
    return ready && store && !broken ? delivery.offer() : null
  }
  function emptyQuiet(value, key) {
    try {
      store.setQuiet(value, key)
      return true
    } catch {
      broken = true
      log("[degraded] work preference unavailable")
      return false
    }
  }
  function rememberControl(key) {
    try {
      store.rememberRequest(key)
      return true
    } catch {
      broken = true
      log("[degraded] control receipt unavailable")
      return false
    }
  }
  function requestReport(text, question) {
    if (otherListRow(question, record)) return reject("刚才的结果还没汇报。请先确认要看的是哪一项。")
    delivery.request(question)
    emit("user", text)
    return { ...accepted, awaitingDisplay: true }
  }
  function confirmSameRoot() {
    return root && resolveParent(ctx)?.id === root
  }
  function release(run) {
    if (!run.activation) return
    if (!run.release) {
      try {
        run.release = Promise.resolve(run.activation.dispose())
      } catch {
        run.release = Promise.reject(Error("cleanup error"))
      }
      run.release.catch(() => {})
    }
    return run.release
  }
  // A sleeping event loop may resume with an already completed promise
  // ahead of its timer. Check wall time before granting a read or accepting proof.
  function withinBudget(run) {
    if (job !== run || closed || run.cause) return false
    const elapsed = Date.now() - run.startedAt
    if (elapsed >= 0 && elapsed < timeout) return true
    requestStop(run, "timeout")
    return false
  }
  function reportStopDelay(run) {
    if (closed || job !== run || broken || !run.cause || run.reportedDelay) return
    run.reportedDelay = true
    log("[degraded] worker stop not confirmed")
    const reply = (run.cause === "timeout" ? "这次等得太久了。" : "") + terminalUnknown +
      (run.change ? "没有发起改查。" : "") + "在后台结束前，我不会再派工作。我们可以继续聊。"
    if (!save({ ...record, status: "unknown", delivered: false, held: paused, reply }))
      emit("notice", storageHint)
  }
  function requestStop(run, cause, key, change) {
    if (run.cause) return
    if (!closed) {
      const stopping = { ...record, status: "cancelling", reply: stopHint }
      // A cancellation or a superseded query must not acquire a retry
      // target on restart just because its stop receipt has not arrived.
      delete stopping.retryGap
      if (change) {
        // Withdraw the original Mac decision in the same write as the stop.
        // The in-chat reminder may still be moved or cancelled while waiting.
        if (record.reminder?.subject === null) {
          const { system, ...time } = record.reminder
          stopping.reminder = time
        }
        stopping.label = changingLabel + change.lookup.label
        stopping.reply = "已申请停止原查询，确认停止后再改查。"
      }
      if (!save(stopping, key)) {
        if (change) return false
        emit("notice", storageHint)
      }
      run.change = change
      run.stoppingAt = Date.now()
      // Acknowledgement has its own deadline. The live activation keeps
      // exclusive ownership of the slot even if its status is uncertain.
      run.stopTimer = setTimeout(() => reportStopDelay(run), stopBudget)
      run.stopTimer.unref?.()
    }
    run.cause = cause
    run.grant?.close()
    run.controller.abort()
    if (run.activation) release(run)
    // The status bar already shows cancellation in progress. Announce
    // timeout only with the verified outcome, via normal foreground delivery.
    if (cause === "timeout") log("[work] timeout, waiting for stop acknowledgement")
    return true
  }
  function reminderCarry(m) {
    if (!m) return ""
    if (m.subject) return "之前那项任务的提醒不变。"
    const status = m.deferred ? "，仍按你的意思暂缓。" : "，到时在这里说新结果。"
    return "提醒仍是 " + reminderLabel(m) + status +
      (m.system?.state === "on" ? "如需 Mac 通知，请重新开启。" : "")
  }
  function revise(row, text, key, target, now, query) {
    const refused = checkRequest(key)
    if (refused) return refused
    const held = !job && editableResult()
    const live = job?.activation && !job.cause && !job.release && !job.uncertain && record.status === "running"
    if (!key || !target || target !== record?.workId || store.focus !== undefined || record.lastSpoken ||
        (!held && !live) || (held && delivery.waiting) || (live && !withinBudget(job)))
      return reject("当前查询已变化或还没就绪。这次没改查。")
    let old = held || job.lookup
    if (held?.availability && !row) {
      if (outdated(held)) return reject("之前的空档已过期，请重新查询。没有预约。")
      // Reconstruct just the original question, retaining the absolute date
      // across midnight. Never treat the old slots as evidence for new ones.
      old = makeAgenda(home(), {
        ...held.window, source: held.source === "ics" ? "ics" : "shared", expectSource: held.source, availability: held.availability,
      }, undefined, held.hash)
    }
    let change
    if (row && old?.ordinal && !old.kind) {
      const lookup = makeLookup(home(), "查一下「" + old.name + "」" + row)
      if (lookup?.error) return reject(lookup.error + "原查询未改动。")
      if (lookup && lookup.hash === old.hash && lookup.name === old.name && lookup.ordinal !== old.ordinal)
        change = { lookup, proof: { name: lookup.name, ordinal: lookup.ordinal, hash: lookup.hash, row: lookup.record } }
    } else if (!row) {
      change = old?.reviseAvailability?.(query, now)
    }
    if (!change) return reject("没能核对新的查询条件。原查询未改动。" + (row ? "" : "没有预约。"))
    const carry = reminderCarry(record.reminder)
    if (held) {
      const parent = resolveParent(ctx)
      if (parent?.id !== root || !stillMatches(home(), change.proof))
        return reject("没能确认原会话或资料。这次没改查。")
      const result = startWork(change.lookup, parent, { key, text, replacing: true })
      if (result.accepted) emit("assistant", "已改查「" + change.lookup.label + "」。" + carry)
      return result
    }
    if (!requestStop(job, "revision", key, change)) return reject(storageHint)
    emit("user", text)
    emit("assistant", "我先停下原查询，确认停止后再查「" + change.lookup.label + "」。" + carry)
    return accepted
  }
  async function execute(run, plan, parent) {
    let answer
    run.startedAt = record.at
    run.timer = setTimeout(() => requestStop(run, "timeout"), timeout)
    run.timer.unref?.()
    let phase = "preset"
    try {
      const { lookup, task } = plan
      if (lookup) {
        if (!(await registered)) throw Error("reader not available")
        const rows = await ctx.agentPresets.list()
        if (!rows.some((r) => r.id === "yunxi-readonly" && !r.broken))
          throw Error("reader preset unavailable")
      }
      if (!withinBudget(run) || !confirmSameRoot()) throw Error("invalid request scope")
      const cwd = path.join(home(), "work", "worker")
      fs.mkdirSync(cwd, { recursive: true, mode: 0o700 })
      if (!fs.lstatSync(cwd).isDirectory()) throw Error("invalid cwd")
      phase = "activation"
      const agentOptions = cloudAgentOptions()
      const activation = await ctx.subagents.startActivation({
        provider: "spawn",
        ...(agentOptions ? { agentOptions } : {}),
        parent,
        delivery: "caller",
        signal: run.controller.signal,
        cwd,
        label: "云熙 · 后台工作",
        agentPreset: lookup ? "yunxi-readonly" : plan.preset,
        prompt: [
          {
            type: "text",
            text: lookup
              ? lookup.prompt
              : "请在授权范围内处理以下任务，只回报已确认的结果、来源和未完成的部分。不要复述工具流水。遇到需要授权的步骤请停下。\n" +
                task,
          },
        ],
      })
      phase = "result"
      run.activation = activation
      const authorized = () => withinBudget(run) && !broken &&
        !run.controller.signal.aborted && state.connected && confirmSameRoot()
      if (!authorized()) release(run)
      else if (lookup) run.grant = grantRead(activation.childId, lookup, authorized)
      const result = await activation.result
      withinBudget(run)
      answer = interpret(result, lookup)
      if (lookup && answer.status === "done" && !run.grant?.used) {
        answer = { status: "unverified", reply: "没有确认后台实际读取过资料，我先不报结果。" }
      }
      if (
        answer.fact &&
        lookup?.recheck &&
        !run.cause &&
        !closed &&
        !(await lookup.recheck(answer.fact, run.controller.signal))
      ) {
        answer = { status: "unverified", reply: "日程在核对时变动或暂时不可用，我先不报结果。" }
      }
    } catch {
      answer = { status: "failed", reply: "这次后台没有返回有效结果，我没法确认进度。" }
      log("[degraded] worker failure phase=" + phase)
    } finally {
      run.grant?.close()
      try {
        await release(run)
      } catch {
        run.uncertain = true
        log("[degraded] worker disposal failed")
        answer = { status: "unknown", reply: "后台回收失败，我还不能确认任务状态。" }
      }
    }
    clearTimeout(run.timer)
    withinBudget(run)
    clearTimeout(run.stopTimer)
    if (closed || job !== run) return
    if (run.cause && answer.status !== "cancelled") answer = { status: "unknown", reply: terminalUnknown }
    if (run.cause === "timeout") answer.reply = "这次等得太久了。" + answer.reply
    if (!run.uncertain) job = null
    if (!confirmSameRoot()) {
      const { sheetPlan, retryGap, ...prior } = record
      save({ ...prior, status: "unknown", reply: interrupted, held: true })
      emit("notice", "当前工作会话已变化，我没有把旧会话的结果带过来。")
      return
    }
    // An explicit abort acknowledgement is new evidence and can be reported.
    // A late success or missing stop proof cannot replace the earlier warning.
    if (run.reportedDelay && answer.status !== "cancelled") {
      log("[work] late worker settlement after uncertain stop")
      return
    }
    if (run.change) {
      const age = Date.now() - run.stoppingAt
      const current = resolveParent(ctx)
      if (answer.status === "cancelled" && !run.reportedDelay && age >= 0 && age < stopBudget &&
          !broken && state.connected && current?.id === root && record.status === "cancelling" &&
          store.focus === undefined &&
          stillMatches(home(), run.change.proof)) {
        // The request key was saved with the stop intent. Replace the same
        // history slot, but issue a fresh id so a late cancel cannot follow it.
        const result = startWork(run.change.lookup, current, { replacing: true })
        if (!result.accepted) emit("notice", result.reason)
        return
      }
      answer.reply = (answer.status === "cancelled" ? "原查询已停止，但没能重新核对改查条件。" : answer.reply) +
        "没有发起改查，请重新确认。"
    }
    // Only this live, completed, one-read activation can request a new file.
    // A late result, cancellation, failed disposal or reload cannot create one.
    if (answer.status === "done" && answer.fact?.sheet) {
      try {
        answer.fact = plan.lookup.edition(answer.fact, record.sheetPlan.sheet)
        answer.reply = summary(answer.fact)
        // Save the verified locator after disposal and before the atomic, no-clobber publication.
        if (answer.fact.sheet.id && !save({ ...record, checkedSheet: answer.fact })) {
          emit("notice", storageHint)
          return
        }
        plan.lookup.publish(answer.fact)
      } catch {
        answer = { status: "unverified", reply: "没有核实清单文件。请检查原纪要和输出目录，我没有覆盖任何已有文件。" }
        log("[degraded] checklist could not be verified")
      }
    }
    if (answer.fact && !stillMatches(home(), answer.fact))
      answer = { status: "unverified", reply: lookupChangedText(answer.fact) }
    const next = {
      ...record,
      status: answer.status,
      reply: answer.reply,
      at: Date.now(),
      delivered: false,
      held: paused,
    }
    if (answer.status === "unverified" && run.grant?.used && !run.cause && !run.uncertain) {
      const query = plan.lookup?.missingCoverage?.()
      if (query) next.gapQuery = query
    }
    delete next.sheetPlan
    delete next.checkedSheet
    if (next.retryGap) {
      if (run.cause || run.uncertain || next.gapQuery || !["failed", "unverified"].includes(answer.status))
        delete next.retryGap
      else next.reply += retryHint(next)
    }
    if (answer.fact) next.fact = answer.fact
    if (!save(next)) {
      emit("notice", storageHint)
      return
    }
    log("[work] terminal=" + answer.status + " read=" + Boolean(run.grant?.used))
    // Unverified text is display-only and cannot be used as a fact, a command or a future approval.
    delivery.excerpt(record.held ? null : answer.excerpt)
  }
  function subject() {
    return (store?.focus && store.earlier[store.focus - 1]) || record?.lastSpoken || record
  }
  // Never reuse a short reply across a chat, a different receipt, a panel
  // reset or clock rollback. A worker never sees this prompt or the reply.
  function pendingTarget(now) {
    if (!proposal) return null
    const age = now - proposal.at
    if (
      age < 0 ||
      age >= 300000 ||
      proposal.record !== record ||
      proposal.focus !== subject() ||
      !proposal.bubble ||
      state.messages?.at(-1) !== proposal.bubble ||
      state.busy ||
      state.streaming
    ) {
      proposal = null
      return null
    }
    return proposal.target
  }
  function checkRequest(key) {
    if (broken) return reject(storageHint)
    if (!store || !state.connected || !confirmSameRoot()) return reject("没法确认当前 DSH 主会话，没有交给其他会话。")
    if (key && (typeof key !== "string" || !/^[a-zA-Z0-9_-]{8,100}$/.test(key)))
      return reject("消息标识无效。")
    if (store.seen(key)) return { accepted: true, replayed: true }
    return null
  }
  function holdReports(key) {
    if (record) {
      const next = { ...record, held: true }
      if (record.reminder) next.reminder = { ...record.reminder, deferred: true }
      if (!save(next, key)) return false
    } else if (!emptyQuiet(true, key)) return false
    delivery.reset()
    paused = true
    return true
  }
  // Only split a complete read and a trailing, independently parseable
  // report time. Never send the timing instruction or a private aside to DSH.
  function timedRead(text, mode, key, now) {
    if (text.length > 320) return null
    const pair = /^(.+)[，,。？！?!]\s*([^，,。？！?!]+(?:提醒我(?:一下|看结果|看日程)?|告诉我(?:结果)?|跟我说(?:结果)?|汇报(?:结果)?))[。？！?!]*$/u.exec(text)
    if (!pair) return null
    const query = pair[1].trim()
    const prior = record?.fact ?? record?.retryGap
    const gap = availabilityRequest(query, now, prior?.source === "ics" ? prior : undefined)
    if (!gap && mode === "chat") return null
    if (gap?.source === "ics" || (gap?.error && prior?.source === "ics"))
      return reject(gap.error ?? "请先单独查询日历副本里的空档，再设置结果提醒。")
    const refused = checkRequest(key)
    if (refused) return refused
    const time = reminderTime(pair[2].replace(/(?:告诉我|跟我说|汇报)(?:结果)?$/, "提醒我"), now)
    if (!key || !time?.at || time.change || gap?.error || gap?.source === "mac")
      return reject("没有开始查询或设置提醒。请核对共享资料和提醒时间。")
    if (job || record?.reminder || record?.pendingReport || (record && !record.delivered))
      return reject("还有任务、提醒或结果待处理。这次没有开始新查询，也没有改动提醒。")
    const lookup = gap?.availability ? makeAgenda(home(), gap) : makeLookup(home(), query)
    if (!lookup || lookup.error) return reject((lookup?.error ?? "请指定一条共享清单记录或共享日程空档。") + "没有设置提醒。")
    const parent = resolveParent(ctx)
    if (parent?.id !== root) return reject("无法确认工作会话。")
    return startWork(lookup, parent, { key, text, time })
  }
  function renderLetter(text, letter, time, intent, key, linked = false) {
    if (!letter?.fact?.mail || reference(letter) === null)
      return reject("无法核对这封邮件。请先分析已共享的来信。没有发送或预约。")
    let slot
    if (time) {
      const f = time.fact
      if (!f?.availability || f.source !== "export" || reference(time) === null)
        return reject("需要可重新核对的共享日程，不能把示例时间当作实际安排。未发送或预约。")
      if (!f.availability.choice) return reject("先选一个候选时间，例如「选第二段」。未发送或预约。")
      slot = selectedSlot(f)
      if (!slot || !stillMatches(home(), f)) return reject("日程已变更或时间已过，请重新查空档。未发送或预约。")
    }
    const view = verifiedMailView(letter.fact, intent, slot)
    if (!view) return reject("邮件副本已变化或不可用。请重新核对，未发送。")
    let reply = view.text
    if (slot && view.drafted) {
      try {
        store.setDraft({ letter: reference(letter), time: reference(time), style: intent }, key)
        display()
      } catch {
        broken = true
        log("[degraded] could not save draft reference")
        return reject(storageHint)
      }
      reply = "《" + letter.fact.name + "》按共享日程所选空档的起点拟定，未预约。请核对原邮件要求。\n" + reply
    }
    emit("user", text)
    emit("assistant", reply)
    draftBubble = linked || (slot && view.drafted) ? state.messages.at(-1) : null
    return accepted
  }
  // The same file can be produced twice. Bind edits to the selected receipt
  // and the current job so a delayed panel cannot change another edition.
  function visibleSheet() {
    if (!desktop || closed || broken || !state.connected || job || listening() || paused ||
        !record?.delivered || record.held || record.lastSpoken || store?.focus === 0 || !confirmSameRoot())
      return null
    const r = subject()
    if (r?.status !== "done" || !r.fact?.sheet?.id) return null
    // A crash after publication can preserve the start timestamp instead
    // of the completion timestamp. The live work ID survives both paths.
    const edition = r === record ? r.fact.sheet.id : reference(r)
    return { fact:r.fact, id:digest(JSON.stringify([root, record.workId, edition])) }
  }
  function reviewSheet(f, question) {
    if (!desktop || broken || !state.connected || !confirmSameRoot()) return null
    return verifiedSheetView(f, question)
  }
  function remindSheetItem(text, key, schedule, expectedSheet) {
    const refused = checkRequest(key)
    if (refused) return refused
    const target = visibleSheet()
    if (!key || !target || expectedSheet !== target.id)
      return reject("请先选定要跟进的待办清单版本。没有设置提醒。")
    if (record.reminder || record.pendingReport)
      return reject("还有提醒或暂存结果。请先处理原来的那一条，这次没有另设提醒。")
    const { sheetItem, ...time } = schedule
    if (sheetItem > target.fact.sheet.shown)
      return reject("这版待办清单没有第 " + sheetItem + " 条。没有设置提醒。")
    // Freeze the verified edition even if the history index later moves.
    // Never copy an unrelated job ID, raw task, quote or notification grant.
    const source = {
      at: subject().at, kind:"document", status:"done", fact:target.fact, delivered:true,
      held:false, label:"待办跟进", reply:summary(target.fact), sheetItem,
    }
    const preview = itemView(source)
    if (!preview) return reject("原纪要或这版清单文件已变动或不可用。没有设置提醒。")
    if (!save({ ...record, reminder:{ ...time, subject:source } }, key, false, true)) return reject(storageHint)
    delivery.reset()
    emit("user", text)
    emit("assistant", "好，" + reminderLabel(time) + " 在这里提醒你跟进。窗口没开时回来再补。\n" + preview)
    return accepted
  }
  function handle(text, mode, key, expectedWorkId, attachment, revisionId, expectedChoice, expectedSheet, expectedGap, foreground) {
    let taskText = text
    if (closed) return reject("会话已经结束。")
    // A private question may itself mention a meeting, mail or a work result.
    // Only the companion can propose a check-in, with an explicit review.
    if (mode === "chat" && !attachment &&
        /^(?:云熙[，, ]*)?请?(?:那|那就)?(?:[今明晚待稍等过]|后天|再过|一会|[半两一二三四五六七八九十0-9]).{0,32}问(?:问|一下)?我/u.test(text))
      return null
    const now = new Date()
    const checkCopy = copyRecheck(text)
    if (!attachment && checkCopy?.file) return reject("请先选择要核对的 .ics 日历副本。没有读取日历或预约。")
    if (attachment && /\.ics$/i.test(attachment.name)) {
      if (!desktop || !foreground || !key) return reject("请在桌面窗口选择日历副本。")
      if (!store && !broken) restore()
      const refused = checkRequest(key)
      if (refused) return refused
      if (job || delivery.waiting || (record && !record.delivered))
        return reject("还有工作或结果待处理。请先查看上次结果，再查所选日历。")
      const parent = resolveParent(ctx)
      if (parent?.id !== root) return reject("无法确认当前工作会话。")
      let exact
      if (checkCopy) {
        const chosen = lastChoice()
        if (chosen?.fact.source !== "ics")
          return reject("上次没有从日历副本选定的时间。请写明日期和时长，这次还没查。")
        if (!expectedChoice || expectedChoice !== reference(chosen))
          return reject("上次选择已变化，请移除文件，重新选择后核对时间。这次还没查。")
        if (!checkCopy.latest && (store.focus === 0 || (subject()?.fact?.availability?.choice && subject() !== chosen)))
          return reject("请写明要复查「上次选的时间」，这次还没查。")
        const target = exactInterval(chosen.fact, now.getTime())
        if (!target.recheck) return reject(target.text)
        exact = target.recheck
      }
      const lookup = fileAgenda(home(), attachment, text, now, exact)
      if (lookup.error) return reject(lookup.error)
      return startWork(lookup, parent, { key, text })
    }
    const clock = answerClock(text, now)
    if (clock) {
      emit("user", text, false)
      emit("assistant", clock, false)
      return accepted
    }
    if (!store && !broken) restore()
    const computer = computerProgress()
    const status = !attachment && workStatusQuery(text, Boolean(record || computer))
    if (status) {
      const refused = checkRequest(key)
      if (refused) return refused
      if (status.hold ? !holdReports(key) : key && !rememberControl(key)) return reject(storageHint)
      emit("user", text)
      emit("assistant", workStatus(status.scope, record, paused, now.getTime(), computer))
      return accepted
    }
    const last = state.messages?.at(-1)
    const onFailedGap = record?.retryGap && !listening() && isWorkRow(last) && last?.text === record.reply
    const repeat = desktop && !attachment && gapRetryRequest(text, onFailedGap, Boolean(record?.retryGap))
    if (repeat) {
      const refused = checkRequest(key)
      if (refused) return refused
      if (!key || !expectedGap || expectedGap !== gapRetryId() || delivery.waiting)
        return reject("还不能确认你指的是哪次空档查询。请先核对上次结果，或重新说出日期、时段和时长。")
      if (now.getTime() < record.at) return reject("本机时间有变化，请重新指定要查的时段。")
      if (record.retryGap.source === "ics" && /共享日程/.test(text))
        return reject("上次只查了所选日历副本。请重新指定要查的共享日程。")
      const lookup = retryAvailability(home(), record.retryGap, now, repeat.change)
      if (lookup.error) return reject(lookup.error)
      const parent = resolveParent(ctx)
      if (parent?.id !== root) return reject("无法确认原工作会话，这次没查。")
      return startWork(lookup, parent, { key, text })
    }
    const schedule = reminderTime(text, now, record?.reminder?.at)
    if (!attachment && schedule?.sheetItem) return remindSheetItem(text, key, schedule, expectedSheet)
    const itemQuery = text.replace(/[。？！?!，, \t]/g, "")
    if (!attachment && /^(?:我让你|你要|你会|待会儿你要|到时你要|之前让你)提醒我跟进(?:的)?(?:是)?(?:哪一?[条项]|什么)(?:呢|来着)?$/.test(itemQuery)) {
      const refused = checkRequest(key)
      if (refused) return refused
      const m = record?.reminder
      const preview = m?.subject?.sheetItem && desktop && itemView(m.subject)
      emit("user", text)
      emit("assistant", !m?.subject?.sheetItem ? "没有约好的单条待办跟进提醒。" :
        reminderLabel(m) + (m.deferred ? " 的提醒已暂缓。" : " 约好了提醒你。") + "\n" +
        (preview ?? "原纪要或清单文件已变化或不可用，没法核实这条待办。"))
      return accepted
    }
    if (!attachment && desktop && store?.focus === undefined && record?.lastSpoken?.sheetItem) {
      const field = itemField(itemQuery)
      if (field) {
        const refused = checkRequest(key)
        if (refused) return refused
        const answer = itemView(record.lastSpoken, field)
        emit("user", text)
        emit("assistant", answer ?? "原纪要或清单文件已变化或不可用。请重新核对这条待办。")
        return accepted
      }
    }
    const correction = rowCorrection.exec(text)
    if (desktop && attachment === undefined && !schedule) {
      const hasCopy = (record?.fact ?? record?.retryGap)?.source === "ics"
      const timed = timedRead(text, mode, key, now)
      if (timed) return timed
      const row = correction ?? changeRow.exec(text)
      const query = text.replace(/^(?:刚才|之前|正在)(?:查过|查|找)?的(?:那段)?(?:空档|空闲时间|候选时间)[，, ]*/, "")
      if (row || availabilityEdit(query)) {
        // Consult the old request receipt even after the replacement has
        // completed. A stale edit must never become a fresh follow-up.
        if (typeof key === "string" && store?.seen(key)) return checkRequest(key)
        // An id prevents stale edits. It cannot establish that a personal
        // comment about duration or an item is a change of work instructions.
        const explicit = mode === "explicit" || query !== text || (row && /查|改看/.test(text))
        const onTopic = !listening() && isWorkRow(state.messages?.at(-1))
        const liveBound = job && record?.kind === "agenda" && /(?:分钟|小时)/.test(text) &&
          /(?:点|[:：])(?:半|[零一二三四五六七八九十两0-9]+分?)?(?:以后|之后|起)/.test(text)
        if (!explicit && !onTopic && !liveBound && (job || editableResult())) return null
        if (hasCopy && !foreground) return reject("请在桌面窗口改查所选日历副本。")
        if (expectedWorkId != null || revisionId != null || ((job || editableResult()) && (row || record?.kind === "agenda")))
          return revise(row?.[1], text, key, expectedWorkId ?? revisionId, now, query)
      }
    }
    // A delayed retry may now describe a past time. Consult the saved receipt first.
    if (schedule && typeof key === "string" && store?.seen(key) && confirmSameRoot() && !broken)
      return { accepted: true, replayed: true }
    const selected = store?.focus ? store.earlier[store.focus - 1] : null
    const focus = subject()
    const q = text.replace(/[。？！?!，, \t]/g,"")
    const link = linkRequest(text)
    const saved = store?.draft
    const adjacent = draftBubble && state.messages?.at(-1) === draftBubble && isWorkRow(draftBubble) && !listening()
    const sameTime = saved && !listening() && (isWorkRow(state.messages?.at(-1)) || !state.messages?.length) &&
      focus?.fact?.availability && reference(focus) === saved.time && store.focus !== 0
    const edit = draftFollowup(q, adjacent, sameTime)
    if (desktop && (link || edit || availabilityChoice(text) !== null) &&
        expectedChoice !== undefined && expectedChoice !== choiceId()) {
      if (!link && !edit) {
        const refused = checkRequest(key)
        if (refused) return refused
      }
      return reject("候选时间或选择已经变化。请先核对最新记录，未发送或预约。")
    }
    const mailTopic = focus?.fact?.mail || /邮件|回信|草稿/.test(q)
    const previousLetter = record?.fact?.availability && store?.earlier.find(r => !r.fact?.availability)
    if ((mailTopic || adjacent || previousLetter?.fact?.mail) && mailSend.test(q))
      return reject("没有发送邮件。这里可以核对来信、拟回信草稿，不能代发。")
    const aboutLetter = previousLetter && /^(?:上次|刚才|刚刚|之前|上一封|那封|这封).{0,5}(?:邮件|来信|回信)/.test(q) &&
      mailIntent(q.replace(/^(?:之前|上一封)/,""))
    if (link || edit || aboutLetter) {
      const refused = checkRequest(key)
      if (refused) return refused
      if (!desktop || attachment || job || !record?.delivered || record.lastSpoken || store.focus === 0)
        return reject("请先确认当前工作结果和要用的时间。没有发送或预约。")
      if (edit) {
        if (!saved) return reject("没有可核对的带时间回信草稿。没有发送或预约。")
        const entries = [record, ...store.earlier]
        const letters = entries.filter(r => r.fact?.mail && reference(r) === saved.letter)
        const times = entries.filter(r => r.fact?.availability && reference(r) === saved.time)
        const style = edit === "draft" ? saved.style : edit
        const needsTime = ["draft", "short", "formal"].includes(style)
        if (letters.length !== 1 || (needsTime && times.length !== 1))
          return reject("找不到草稿原来使用的邮件或时间，请重新核对。没有发送或预约。")
        return renderLetter(text, letters[0], needsTime ? times[0] : null, style, key, true)
      }
      if (link?.name) {
        // A recalled choice must be explicitly paired with exactly one
        // already delivered letter. Never scan the inbox or guess a name.
        const matches = store.earlier.filter(r => r.fact?.mail && r.fact.name === link.name)
        if (!focus?.fact?.availability || matches.length !== 1)
          return reject("请先问「我上次选的时间是几点」，再指定唯一核对过的邮件全名。没有发送或预约。")
        return renderLetter(text, matches[0], focus, "draft", key)
      }
      if (store.focus !== undefined || !previousLetter?.fact?.mail)
        return reject("请先找回所选时间，再说「把这段时间写进《文件名.eml》的回信草稿」。没有发送或预约。")
      return renderLetter(text, previousLetter, link ? record : null, aboutLetter || "draft", key)
    }
    if (mailTopic && /(?:时间|时段|空档).*草稿/.test(q) && /放|写|填|加/.test(q))
      return reject("请单独说「把选好的时间写进回信草稿」。没有发送或预约。")
    const retry = /^重新整理刚才的(?:待办)?清单[。！!]*$/.test(text)
    const change = sheetEdit(text, record?.sheetPlan)
    if (retry || change) {
      if (broken) return reject(storageHint)
      if (!desktop || !store || !state.connected || !confirmSameRoot() || attachment !== undefined)
        return reject("没法确认当前桌面会话，这次没有修改清单。")
      if (key !== undefined && (typeof key !== "string" || !/^[a-zA-Z0-9_-]{8,100}$/.test(key)))
        return reject("消息标识无效。")
      if (store.seen(key)) return { accepted: true, replayed: true }
      if ((store.focus !== undefined && (retry || !focus?.fact?.sheet)) || record?.lastSpoken ||
          (expectedWorkId != null && expectedWorkId !== record?.workId))
        return reject("当前任务已经变化，请重新确认是哪份清单。")
      if (retry) {
        if (!key || !record?.sheetPlan || record.status !== "unknown" || !record.delivered ||
            job || expectedWorkId !== record.workId)
          return reject("请先查看中断的结果，或说出要整理的文件全名。")
      } else if (record?.sheetPlan && active(record.status)) {
        if (!key || expectedWorkId !== record.workId || record.status !== "running" ||
            !job || job.cause || job.uncertain) return reject("这份清单已变化或正在停止，未修改。")
        if (!save({ ...record, sheetPlan: { ...record.sheetPlan, sheet: change } }, key)) return reject(storageHint)
        emit("user", text)
        emit("assistant", "已记下，" + sheetRules(change) + "。我还在核对这份纪要。")
        return accepted
      } else if (focus?.fact?.sheet) {
        const target = visibleSheet()
        if (!key || !target || target.id !== expectedSheet)
          return reject("当前清单版本还没确认或已经改变。请先回看要修改的待办清单。")
        if (!stillMatches(home(), target.fact))
          return reject("原纪要或清单文件已变化或不可用。没有生成新版。")
      }
    }
    // A terse new condition is meaningful only against the delivered
    // foreground result. References do not transfer across another job,
    // a reminders menu or a private chat without an explicit work anchor.
    const anchored = /^(?:刚才|上次)(?:的)?那份清单[，, ]*/
    const lastTable = focus === record && record?.delivered && record.fact?.kind === "table" &&
      store?.focus === undefined && (isWorkRow(state.messages?.at(-1)) || anchored.test(text)) ? record.fact : null
    let table = desktop && !retry && !schedule && (!attachment || /\.json$/i.test(attachment.name)) ?
      tableRequest(lastTable ? text.replace(anchored,"") : text, lastTable) : null
    if (table?.error) return reject(table.error)
    if (table && attachment && table.name !== attachment.name) return reject("文件名和问题对不上。")
    if (table) {
      if (!key || !state.connected || !confirmSameRoot()) return reject("请在当前桌面会话里重新发起统计。")
      mode = "work"
    }
    const turn = retry || table || focus?.kind === "table" ? null : listTurn(text, {
      subject: focus,
      menu: store?.focus === 0,
      pending: pendingTarget(now.getTime()),
      workContext: isWorkRow(state.messages?.at(-1)),
    })
    // "哪个" after private conversation need not refer to a calendar at all.
    const slotReference = focus?.fact?.availability && isWorkRow(state.messages?.at(-1)) &&
      /^(?:我|我们)?(?:刚才|上次)?(?:我)?选(?:的|了|的是|定了)哪一?个(?:呢|来着)?$/.test(q)
    const review = retry || table ? null :
      historyQuestion(slotReference ? q.replace(/哪一?个/, "哪段") : text, store, record, now, turn, reviewSheet)
    if (review && !review.recheck) {
      if (broken) return reject(storageHint)
      if (!store || !state.connected || !confirmSameRoot()) return reject("没法确认当前 DSH 主会话，未读取记录。")
      if (key && (typeof key !== "string" || !/^[a-zA-Z0-9_-]{8,100}$/.test(key))) return reject("消息标识无效。")
      if (store.seen(key)) return { accepted: true, replayed: true }
      let reply = review.text
      const selects = Object.hasOwn(review, "focus")
      const clearReminder = selects && review.focus === undefined && record?.lastSpoken && !active(record.status)
      if (review.latest) {
        const question = review.ask.replace(/^的/, "")
        if (!active(record.status)) {
          if (clearReminder && !save({ ...record, lastSpoken: undefined })) return reject(storageHint)
          if (!select(undefined)) return reject(storageHint)
          return requestReport(text, question)
        }
        reply = followup(question, record) ?? record.reply
      }
      if (clearReminder) {
        if (!save({ ...record, lastSpoken: undefined }, key)) return reject(storageHint)
      } else if (selects && record) {
        if (!select(review.focus, review.choices, key)) return reject(storageHint)
      } else if (key && !rememberControl(key)) return reject(storageHint)
      emit("user", text)
      emit("assistant", reply)
      if (review.briefQuestion !== undefined) noteBrief(subject()?.fact, review.briefQuestion)
      return accepted
    }
    let doc = retry ? record.sheetPlan : table ? null : documentRequest(text, store?.focus === 0 ? null : focus, mode === "explicit")
    if (doc?.sheet && doc.original && change && focus?.fact?.sheet) {
      // Only the verified edition can supply the unchanged options.
      doc = { ...doc, basedOn: focus.fact }
    } else if (doc?.sheet && doc.original && (store?.focus !== undefined || focus?.delivered !== true)) {
      return reject("请先查看原结果，或说出要整理的文件全名。")
    }
    if (doc?.error) return reject(doc.error)
    if (doc?.mail && !desktop) return reject("请在云熙桌面版选择工作邮件。")
    if (doc?.sheet && !desktop) return reject("请在云熙桌面版生成待办清单。")
    if (doc) mode = "work"
    const gapSubject = focus === record && record?.delivered && store?.focus === undefined &&
      !record.fact?.availability?.exact
      ? (record.fact?.availability ? record.fact : record.gapQuery) : null
    const changeDay =
      focus?.kind === "agenda" &&
      /^(?:我)?(?:说错了|搞错了|弄错了|纠正一下)[，, ]*(?:帮我|我要)?(?:查|看|是|应该是|换成)?(?:一下)?((?:明早|明晚|今天|明天|后天|昨天)(?:凌晨|上午|早上|中午|下午|晚上|全天)?)[。！!]*$/.exec(
        text,
      )
    if (store?.focus !== undefined && changeDay && !/(?:查|看)/.test(text))
      return reject("刚才在回看记录。请明确说要重新查的日期和日历。")
    if (changeDay && ((!focus.fact && !gapSubject) || focus.fact?.source === "mac"))
      return reject("请再说一次要查的日期和日历名称。这次还没查。")
    const currentGap = gapSubject?.availability
    const pick = !doc && currentGap ? availabilityChoice(text) : null
    if (pick !== null && gapSubject.source === "ics" && (!foreground || !key))
      return reject("请在桌面窗口选择日历副本里的时间。")
    if (pick !== null && !record.fact) return reject("还没有核实的空档可以选。没有预约。")
    const gapText =
      changeDay && currentGap ? changeDay[1] + "有连续" + currentGap.minutes + "分钟的空档吗" : text
    const gap = schedule || doc || table ? null : (review?.recheck ?? availabilityRequest(gapText, now, gapSubject))
    if (changeDay && focus?.fact?.source === "ics")
      return reject("换日期需要重新选择日历副本。这次没有查其他日历。")
    if (gap?.source === "ics" && (!foreground || !key)) return reject("请在桌面窗口改查所选日历副本。")
    if (gap?.availability && changeDay && currentGap) gap.expectSource = gapSubject.source
    const agenda =
      schedule || doc || table
        ? null
        : (gap ?? calendarRequest(changeDay ? "查一下" + changeDay[1] + "的共享日程" : text, now))
    if (agenda?.error) return reject(agenda.error)
    if (schedule?.error) return reject(schedule.error)
    if (agenda || pick !== null) mode = "work"
    if (
      currentGap &&
      pick === null &&
      !agenda &&
      !doc &&
      /^(?:那就|就|先|请|麻烦)?(?:帮我|替我|给我)?(?:(?:选|第).{0,12}(?:段|个).*(?:约|邀请|发给|安排|订|记到|放到)|(?:预约|约上|约第|约一下|订第|安排第|添加到日历|写入日历|发出邀请|发邀请|把.{0,8}(?:段|个).*(?:预约|约上|订下|日历)))/.test(
        text,
      )
    )
      return reject("没有预约或发送邀请。可以先说「选第二段」，只记下你的选择。")
    if (!retry && mode !== "chat" && retrospective(text))
      return reject("没能确定你想回看哪一项。这次没有重新查，可以问我「最近查了哪些」。")
    if (
      !schedule &&
      !doc &&
      !cancelAlert.test(text) &&
      !alertStatus.test(text) &&
      !quiet.test(text) &&
      /(?:^(?:云熙[，, ]*)?(?:请|麻烦)?你?(?:帮我|给我)?(?:记得)?提醒我|^(?:请|那|帮我|今天|明天|后天|今晚|明晚|明早|今天先别|先别|\d+:).{0,32}提醒我)/.test(
        text,
      ) &&
      !/^.*(?:不要|别|不用)提醒我/.test(text)
    )
      return reject("我还没设提醒。这里能约定一个明确的时间，提醒你刚才的查询结果。")
    if (correction && focus?.kind === "table")
      return reject("刚才的统计按结果排序。要查原清单的一项，请说出文件名和原序号。")
    if (correction && focus?.kind === "document")
      return reject("刚才查的是文档。可以说「刚才那份文档，改查『验收』」。")
    if (correction && store?.focus !== undefined && (!selected?.fact?.name || !/(?:查|看)/.test(text)))
      return reject("刚才在回看记录。请明确说要重新查的清单和序号。这次还没查。")
    // Asking for the current result is a one-off, not permission to
    // interrupt the story with the next job or a private follow-up.
    const once = listening() && !paused && record && resume.test(text) && /结果|汇报|工作/.test(text)
    const control =
      once ||
      turn ||
      schedule ||
      cancelledResult.test(text) ||
      cancelAlert.test(text) ||
      alertStatus.test(text) ||
      cancel.test(text) ||
      quiet.test(text) ||
      (paused && resume.test(text)) ||
      (correction && (focus?.fact || active(record?.status)))
    // A reminder may have just spoken about an older job. Pronouns refer to that message.
    const aboutReminder =
      record?.lastSpoken &&
      store?.focus === undefined &&
      !agenda &&
      !doc &&
      !control &&
      !/(?:进度|现在的|当前|查询|工作|任务)/.test(text) &&
      followup(text, focus)
    // A stale short follow-up can lose its work context and look like
    // private chat. Check for an old receipt only after validating targets.
    if (mode === "chat" && !control && !aboutReminder && !(record && followup(text, record))) {
      if (typeof key === "string" && store?.seen(key)) return checkRequest(key)
      return null
    }
    const refused = checkRequest(key)
    if (refused) return refused
    const say = (reply) => {
      if (key && !store.seen(key) && !rememberControl(key)) return reject(storageHint)
      emit("user", text)
      emit("assistant", reply)
      return accepted
    }
    if (pick !== null) {
      if (!Number.isSafeInteger(pick) || pick < 1 || pick > currentGap.ranges.length)
        return reject("这次没有这个序号的候选时间。没有预约。")
      const pickedAt = Date.now()
      if (outdated(record.fact, pickedAt) || !stillMatches(home(), record.fact))
        return reject("日程已变化或候选已经过期。请重新查空档，没有预约。")
      const fact = { ...record.fact, availability: { ...currentGap, choice: pick, pickedAt } }
      const reply = availabilitySummary(fact)
      if (!save({ ...record, fact, reply }, key)) return reject(storageHint)
      return say(reply)
    }
    if (turn?.error) return reject(turn.error)
    if (turn?.decline) {
      proposal = null
      return say("好，没查。")
    }
    if (correction && !focus?.fact && active(record?.status))
      return reject("上一件还在办，尚未改查。可以先取消刚才的任务，等我确认停止后再查。")
    if (turn) {
      if (turn.field) {
        if (active(focus.status)) return say(focus.reply)
        if (focus === record && !record.delivered) return requestReport(text, turn.field)
        return say(followup(turn.field, focus) ?? focus.reply)
      }
      if (job || active(record?.status)) return reject("上一件还在办。这次没有改查。")
      if (!record?.delivered) return reject("上一件的结果还没汇报。请先问我「刚才的结果呢」。")
      if (turn.offer) {
        if (state.busy || state.streaming) return reject("等我把这句话说完，再跟你确认要查哪一项。")
        const { name, ordinal } = turn.offer
        const label = "「" + name + "」第 " + ordinal + " 项"
        const hint = turn.retry
          ? (focus.status === "unknown" ? "上次的状态还没确认。" : "") + "要重新查" + label + "吗？"
          : "要我另查" + label + "吗？"
        const result = say(hint + "要查就回「查吧」。")
        if (!result.accepted) return result
        proposal = { record, focus, target: turn.offer, at: now.getTime(), bubble: state.messages?.at(-1) }
        return result
      }
      proposal = null
      taskText = "查一下「" + turn.read.name + "」第" + turn.read.ordinal + "项"
      mode = "work"
    }
    if (aboutReminder) {
      noteBrief(focus?.fact, text)
      return say(aboutReminder)
    }
    if (cancelledResult.test(text)) {
      if (!record?.pendingReport) return say("没有取消提醒后还没汇报的旧结果。")
      delivery.request("", record.pendingReport)
      emit("user", text)
      return { ...accepted, awaitingDisplay: true }
    }
    if (cancelAlert.test(text)) {
      if (!record?.reminder) {
        if (key && !rememberControl(key)) return reject(storageHint)
        return say("现在没有约好的结果提醒。")
      }
      const { reminder, ...rest } = record
      // An older unreported receipt otherwise exists only on this timer.
      if (reminder.subject && !reminder.subject.delivered) rest.pendingReport = reminder.subject
      if (!save(rest, key)) return reject(storageHint)
      delivery.reset()
      return say("这次提醒取消了。" + (rest.pendingReport
        ? "原来的结果还在，想看时问我「之前提醒的结果呢」。"
        : paused ? "工作结果会留到你问我时再说。" : ""))
    }
    if (alertStatus.test(text)) {
      return say(
        record?.reminder
          ? "我记的是 " +
              reminderLabel(record.reminder) +
              "（" +
              record.reminder.zone +
              "）" +
              (record.reminder.deferred ? "，按你的意思先不打扰。" : "，到时在这儿提醒你。")
          : "现在没有约好的结果提醒。",
      )
    }
    if (schedule) {
      if (schedule.change) {
        if (!record?.reminder) return reject("现在没有可以改期的结果提醒。这次没设提醒。")
        const { change, ...time } = schedule
        const { system, ...prior } = record.reminder
        const choice = job?.change && !prior.subject ? {} : noticeChoice(prior.subject ?? record)
        const reminder = { ...prior, ...time, ...choice }
        if (!save({ ...record, reminder }, key)) return reject(storageHint)
        delivery.reset()
        return say("原来的提醒改到 " + reminderLabel(reminder) + "。" +
          (reminder.deferred ? "仍按你的意思暂缓，等你说可以汇报。" : "到时在这里提醒你。") +
          (system?.state === "on" ? "改期后如需 Mac 通知，请重新开启。" : ""))
      }
      if (store.focus !== undefined) return reject("刚才在回看记录。请先确认要提醒的那次查询，我还没设提醒。")
      if (record?.pendingReport) return reject("还有一条暂存的旧结果。先问我「之前提醒的结果呢」，再约新的提醒。")
      if (!record) return reject("还没有能提醒你的查询结果。这次没设提醒。")
      if (record.reminder) return reject("已有一条结果提醒。要改时间，可以说「把提醒改到明早九点」。")
      if (
        !save({ ...record, held: true, reminder: { ...schedule, ...(job?.change ? {} : noticeChoice(record.lastSpoken ?? record)), subject: record.lastSpoken ?? null } }, key)
      )
        return reject(storageHint)
      paused = true
      return say("好，" + reminderLabel(schedule) + " 在这儿提醒你。到时如果窗口没开，回来再补。")
    }
    if (cancel.test(text)) {
      // A delayed first request has no replay entry. Only cancel the job
      // the panel saw, never a successor with the same visible label.
      const target = job ? record.workId : null
      if (expectedWorkId !== undefined && expectedWorkId !== target)
        return reject("当前任务已变化，没执行这次取消。请核对后重新输入。")
      if (job?.change && !job.reportedDelay) {
        if (!key || expectedWorkId !== target) return reject("这次没能核对要取消的查询。")
        if (!save({ ...record, label: job.lookup.label, reply: stopHint }, key)) return reject(storageHint)
        job.change = null
        return say("已撤下改查，原查询还在等后台确认停止。")
      }
      if (job && !job.cause && !job.uncertain) {
        requestStop(job, "user", key)
        return say(stopHint)
      }
      if (key && !rememberControl(key)) return reject(storageHint)
      if (job?.uncertain || job?.reportedDelay) return say(terminalUnknown)
      if (job) return say(stopHint)
      return say("当前没有已知正在执行的任务。" + (record?.status === "unknown" ? record.reply : ""))
    }
    if (quiet.test(text)) {
      // Hold delivery immediately. Only a confirmed private pause can
      // consume a joint request ID, otherwise retry must still be possible.
      const both = desktop && /打扰我|催我/.test(text)
      if (!holdReports(both ? undefined : key)) return reject(storageHint)
      if (both) return {
        finishQuiet(saved) {
          if (!saved || closed || !state.connected || !confirmSameRoot())
            return reject("工作汇报已暂停，私人回访暂停还没确认。请重连后再发一次。")
          if (key && !rememberControl(key)) return reject(storageHint)
          emit("user", text)
          return accepted
        },
      }
      emit("user", text)
      return accepted
    }
    if (once) {
      if (!active(record.status) && !record.delivered) return requestReport(text, "")
      return say(documentDelivery(record) ?? record.reply)
    }
    if (resume.test(text) && paused) {
      if (record) {
        const next = { ...record, held: false }
        delete next.lastSpoken
        if (next.reminder) {
          next.reminder = { ...next.reminder, deferred: false }
          // Releasing an overdue older reminder must not also release a
          // different unseen job. The original stays durable until display.
          if (reminderDue(next) && next.reminder.subject && !next.delivered) next.held = true
        }
        if (!save(next, key)) return reject(storageHint)
      } else if (!emptyQuiet(false, key)) return reject(storageHint)
      paused = Boolean(record?.held)
      delivery.reset()
      if (reminderDue(record)) {
        delivery.requestReminder()
        emit("user", text)
        return { ...accepted, awaitingDisplay: true }
      }
      if (record && !record.delivered && !active(record.status)) return requestReport(text, "")
      return say(workStatus("open", record, paused, now.getTime(), computer))
    }
    const answer = agenda || doc || turn || table ? null : followup(text, record)
    if (answer) {
      if (store.focus !== undefined && !select(undefined)) return reject(storageHint)
      if (!active(record.status)) {
        if (!record.delivered) return requestReport(text, text)
        if (record.lastSpoken && !save({ ...record, lastSpoken: undefined })) return reject(storageHint)
      }
      const result = say(followup(text, record) ?? record.reply)
      noteBrief(record.fact, text)
      return result
    }
    if (correction && focus?.fact?.name) {
      taskText = "查一下「" + focus.fact.name + "」" + correction[1]
      mode = "work"
    }
    if (mode === "chat") return null
    if (job?.uncertain || job?.reportedDelay) return reject("前一件工作仍未确认停止，暂时不能继续派工。")
    if (job) return reject("上一件还在办。这件还没接下，文字给你留着。")
    if (record && !record.delivered && (!record.reminder || record.reminder.subject))
      return reject("上次的结果还没说。先问我上次的结果，再交代下一件吧。")
    if (table && attachment !== undefined) {
      if (!desktop || !key || !state.connected || !confirmSameRoot()) return reject("无法确认清单交办。")
      table = shareTable(home(), table, attachment)
      if (table.error) return reject(table.error)
    } else if(attachment!==undefined){
      if(!desktop||(!doc?.sheet&&!doc?.mail)||!key||!state.connected||!confirmSameRoot())return reject("无法确认文档交办，本次没有接收。")
      doc=shareDocument(home(),doc,attachment)
      if(doc.error)return reject(doc.error)
    }
    const lookup = table ? makeTable(home(), table) : doc
      ? makeDocument(home(), doc)
      : agenda
        ? makeAgenda(home(), agenda, nativeRead)
        : makeLookup(home(), taskText)
    if (lookup?.error) return reject(lookup.error)
    if (
      turn?.read &&
      (!lookup ||
        lookup.name !== turn.read.name ||
        lookup.ordinal !== turn.read.ordinal ||
        (turn.read.hash && turn.read.hash !== lookup.hash))
    ) {
      return reject("清单在这期间变了。这次没查，请重新说出文件名和序号。")
    }
    const parent = resolveParent(ctx)
    if (!parent || parent.id !== root) return reject("无法确认工作会话。")
    // A general desktop worker cannot currently enforce the project approval boundary.
    if (!lookup) {
      if(process.env.YUNXI_OPENAI_LAUNCH)return reject("我没执行这项操作。可以查共享清单、日程、文档和邮件副本。电脑操作支持单独查询系统应用状态或按需启动，例如「打开计算器」，需要你确认。")
      if (mode !== "explicit" || !/^(?:联网查|搜索公开资料|网上查|上网查)/.test(taskText)) {
        return reject(
          "还没有能安全执行这项操作的工具。我可以查共享清单、日程、文档原文，整理文档重点，或用 /work 联网查 加上公开查询内容。",
        )
      }
      if (
        taskText.length > 500 ||
        /[\r\n]|https?:|个人|私密|口令|聊天记录|银行卡|住址|[0-9]{9}/i.test(taskText)
      )
        return reject("请只写可以公开搜索的关键词。")
    }
    if (!lookup && /(?:api.?key|密码|令牌|密钥|authorization|bearer)/i.test(taskText))
      return reject("这条里可能有凭证，请去掉敏感信息再交办。")
    return startWork(lookup, parent, { key, text, taskText })
  }
  function startWork(lookup, parent, { key, text, taskText, time, replacing = false }) {
    const r = {
      workId: randomUUID(),
      status: "running",
      ...(lookup?.kind ? { kind: lookup.kind } : {}),
      ...(lookup?.sheetPlan ? { sheetPlan: lookup.sheetPlan } : {}),
      label: lookup?.label ?? "当前任务",
      at: Date.now(),
      reply: "我还在查，有结果再告诉你。",
      held: paused,
      delivered: false,
    }
    if (desktop && lookup?.recoveryQuestion) {
      const question = lookup.recoveryQuestion()
      if (question) r.retryGap = question
    }
    if (record?.pendingReport) r.pendingReport = record.pendingReport
    if (replacing && record.lastSpoken) r.lastSpoken = record.lastSpoken
    if (time) {
      r.held = true
      r.reminder = { ...time, ...noticeChoice(r), subject: null }
    } else if (replacing && record.reminder?.subject === null) {
      const { system, ...same } = record.reminder
      r.reminder = { ...same, ...noticeChoice(r) }
    } else if (record?.reminder) {
      const { reminder, lastSpoken, ...subject } = record
      r.reminder = { ...reminder, subject: reminder.subject ?? subject }
    }
    if (!save(r, replacing ? key : key || randomUUID(), !replacing)) return reject(storageHint)
    paused = r.held
    if (text) emit("user", text)
    if (time) emit("assistant", "我先查，" + reminderLabel(time) + " 在这里告诉你结果。")
    state.route = null
    job = { controller: new AbortController(), lookup }
    void execute(job, { lookup, task: taskText, preset: "chat" }, parent)
    return accepted
  }
  return {
    handle,
    displayed: delivery.displayed,
    captureView: delivery.captureView,
    systemNotice,
    invalidate() {
      proposal = draftBubble = null
      delivery.reset()
    },
    previousWork,
    // Only the checked, delivered current job has a place in this transcript.
    displayKey() {
      return desktop && !broken && !closed && record?.status==="done" && record.delivered && !record.held &&
        !record.lastSpoken && record.workId && confirmSameRoot()
        ? digest(JSON.stringify([root,record.workId,record.at])) : null
    },
    sheetId() {
      return visibleSheet()?.id ?? null
    },
    openSheet(id) {
      const target = visibleSheet()
      return target && target.id === id ? verifiedSheetView(target.fact, "", true) : null
    },
    reportsPaused: () => paused,
    canCheckIn: () =>
      !!(
        store &&
        !closed &&
        !broken &&
        !job &&
        !delivery.waiting &&
        !pendingTarget(Date.now()) &&
        !active(record?.status) &&
        !(record && !record.delivered && !record.held) &&
        confirmSameRoot()
      ),
    restore,
    flush,
    health: () => ({ bound: Boolean(confirmSameRoot()), readerReady, storageError: broken }),
    stop() {
      closed = true
      delivery.reset()
      if (job) {
        clearTimeout(job.timer)
        clearTimeout(job.stopTimer)
        requestStop(job, "shutdown")
      }
      void registered.then((dispose) => dispose?.()).catch(() => log("[degraded] reader cleanup failed"))
    },
  }
}
