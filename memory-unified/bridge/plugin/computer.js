import { randomUUID } from "node:crypto"
import fs from "node:fs"
import path from "node:path"
import { cloudAgentOptions } from "./local/parent.js"
import { grantComputer } from "./computer-guard.js"

// Selectors are constants for Apple system apps. Neither user nor model text becomes code.
const apps = [
  ["计算器","Calculator","calculator"], ["文本编辑","TextEdit","TextEdit"],
  ["预览","Preview","Preview"], ["时钟","Clock","clock"], ["词典","Dictionary","Dictionary"],
  ["日历","Calendar","iCal"], ["备忘录","Notes","Notes"], ["提醒事项","Reminders","reminders"],
].map(([name,en,bundle])=>Object.freeze({name,en,bundle:"com.apple."+bundle,path:"/System/Applications/"+en+".app"}))

export function computerRequest(raw) {
  if (typeof raw !== "string" || raw.length > 100 || /[\r\n]/.test(raw)) return null
  const text = raw.trim().replace(/^(?:云熙[，, ]*)?(?:请|麻烦)?(?:你)?(?:现在)?(?:帮我|给我|替我)?/,"")
    .replace(/[ 。！？?！!]+$/u,"").replaceAll(" ","")
  if (/^(?:能不能|能|可以|会)(?:直接|用DSH)?(?:操作|控制|操控)(?:我的|这台)?电脑(?:吗|么)?$/i.test(text) ||
      /^(?:检查一下|检查|查一下|看看|看一下)?(?:DSH的?)?(?:电脑操作|电脑操控|电脑控制)(?:权限|功能)?(?:开了吗|开启了吗|是否可用|能用吗|可用吗|状态|怎么样了|正常吗)$/i.test(text) ||
      /^(?:检查一下|检查|查一下|看看|看一下)(?:DSH的?)?电脑(?:操作|操控|控制)权限$/i.test(text))
    return {kind:"permissions"}
  const open = /^打开(?:一下)?(.+)$/.exec(text)
  const status = /^(?:查一下|查查|查|检查一下|看看|看一下)?(.+?)(?:是否正在运行|是否在运行|是否运行|有没有在运行|正在运行吗|在运行吗|开着吗|打开了吗|是不是开着的)$/.exec(text)
  const target = (open || status)?.[1]?.toLowerCase()
  const app = apps.find(a=>a.name === target || a.en.toLowerCase()===target)
  if (!app) return null
  return {kind:open ? "open" : "status",app}
}

function native(ctx) {
  return ctx.get("cuaEnabled") === true && ctx.get("computerUse")?.providerName === "dsh-cua"
}
export async function systemReport(ctx, timeoutMs=2300) {
  let timer
  try {
    if (!native(ctx)) throw Error()
    const access = ctx.get("cuaAccess")
    const result = await Promise.race([access.systemStatus(),new Promise((_,reject)=>{
      timer = setTimeout(reject,timeoutMs)
    })])
    if (!native(ctx) || typeof ctx.get("cuaAccess")?.systemStatus !== "function" || result?.platform !== "darwin" ||
        typeof result.accessibility !== "boolean" || typeof result.screenRecording !== "boolean") throw Error()
    const word = b=>b ? "已授权" : "未授权"
    const ready = result.accessibility && result.screenRecording
    return {ready,text:"DSH 原生电脑操作已开启。Mac 辅助功能"+word(result.accessibility)+"，屏幕录制"+word(result.screenRecording)+"。"+
      (ready ? "可以让我查计算器是否在运行，或打开计算器。每次先跟你确认，具体应用还要经过 DSH 授权。" :
        "请到 DSH 的「插件 → 自动电脑操作」里检查权限。")}
  } catch {
    return {ready:false,degraded:true,text:"暂时无法确认 DSH 的原生电脑操作权限。请检查「插件 → 自动电脑操作」，我没有操作任何应用。"}
  } finally { clearTimeout(timer) }
}

const preset = "yunxi-computer"
function register(ctx) {
  return ctx.agentPresets.register({id:preset,name:"云熙 · 逐次确认电脑操作",order:100,plugins:[
    {id:"tool-registry-native",name:"@deepseek-ai/dsh-tool-registry-native",config:{allow:["cua_run_code"]}},
    {id:"computer-guard",name:"@local/dsh-yunxi/computer-guard"},
  ]})
}

function planFor({app,kind}) {
  if (!apps.includes(app) || !["open","status"].includes(kind)) throw Error()
  const discovery={method:"findApps",params:{query:app.path}}
  const caps={method:"getCapabilities",params:{}}
  const steps=[caps,discovery]
  if(kind==="open") steps.push(caps,{method:"getApp",params:{selector:app.path}},discovery)
  const description=(kind==="open" ? "按需启动并核对" : "仅核对运行状态 · ")+app.name
  // Filter inside DSH. Never return discovery rows, titles, PIDs or screenshots.
  const code=`
    const caps = await cua.getCapabilities()
    if (caps.platform !== "macos" || caps.sessionLocked !== false ||
        !caps.permissions.accessibility || !caps.permissions.screenRecording ||
        !caps.methods.includes("findApps") || (${kind==="open"} && !caps.methods.includes("getApp"))) throw Error("unavailable")
    const target = ${JSON.stringify(app)}
    const lookup = async () => {
      const rows = await cua.findApps(target.path)
      const scoped = rows.filter(a => a.id === target.bundle && a.identity === target.path)
      return rows.length === 1 && scoped.length === 1 ? scoped[0].isRunning : null
    }
    let running = await lookup()
    if (running === false && ${kind==="open"}) {
      await cua.getApp(target.path)
      running = await lookup()
    }
    inspect(running === true ? "running" : running === false ? "stopped" : "unknown")
  `
  return {program:{code,description},steps}
}

export async function executeComputer({ctx,home,spec,sessionId,signal,valid,onSelect,log}) {
  const {program,steps} = planFor(spec)
  const id=randomUUID()
  let handle,grant,unregister
  const alive=()=>!signal.aborted && valid() && native(ctx) &&
    (!handle || ctx.agentPresets.composedPreset(handle.agent.ctx)===preset)
  if (!alive()) throw Error()
  const work=path.join(fs.realpathSync(home),"work")
  if (!fs.lstatSync(work).isDirectory()) throw Error()
  const cwd=path.join(work,"computer")
  try { fs.mkdirSync(cwd,{mode:0o700}) } catch(error) { if(error.code!=="EEXIST") throw error }
  if (!fs.lstatSync(cwd).isDirectory() || fs.realpathSync(cwd)!==cwd) throw Error()
  try {
    unregister=await register(ctx)
    if (!alive()) throw Error()
    handle=await ctx.agents.create({sessionId,signal,meta:{cwd,agentPreset:preset},
      agentOptions:cloudAgentOptions() ?? ctx.agentDefaultModel.currentSelection(),
      setup:async scope=>{await ctx.agentPresets.mount(scope,preset)}})
    const {agent}=handle
    const tools=agent.ctx.get("tools")
    const entries=tools.getAll(agent)
    if (!alive() || agent.id!==sessionId || entries.length!==1 || entries[0].name!=="cua_run_code") throw Error()
    grant=grantComputer(agent,{id,program,steps,valid:alive,onSelect})
    const gate=tools.guard(exec=>{
      if(exec.agent===agent && (!alive() || exec.rootCallId!==id)) return "已停止或切换了电脑操作。"
    })
    let results
    try {
      const batch=await tools.execute({agent,signal,calls:[{type:"tool_call",id,name:"cua_run_code",arguments:JSON.stringify(program)}]})
      results=batch.results
    } finally { gate() }
    const result=results?.[0]?.result
    const count=grant.count()
    log("[computer] native steps "+count+" of "+steps.length)
    if(!alive() || results?.length!==1 || results[0].callId!==id || result?.isError!==false ||
        result.value?.sandbox?.denied!==false || result.value.logs?.length!==1) throw Error()
    const status=result.value.logs[0].trim()
    if(status==="running" && (count===2 || count===steps.length)) return status
    if(status==="stopped" && count===2 && spec.kind==="status") return status
    throw Error()
  } finally {
    grant?.close()
    try { await handle?.dispose() } finally { await unregister?.() }
  }
}

// The confirmation card lives for one desktop boot. Dropping the Agent, closing
// the owner, or losing the approval never schedules another attempt.
export function computerDesk({ctx,home,valid,emit,log,run=executeComputer,now=Date.now,defer=false}) {
  let task=null, last=null
  const used=new Set()
  function finish(t,text,phase="未核实") {
    if (task!==t) return
    clearTimeout(t.timer)
    task=null
    if (valid()) {
      last={text,phase,app:t.spec.app.name,pending:defer && Boolean(t.controller)}
      if(!last.pending) emit("assistant",text)
    }
  }
  function cancel(t) {
    if (!t || task!==t) return
    if (t.controller) {
      t.controller.abort()
      log("[computer] cancellation requested")
    } else finish(t,"已取消，没有调用 DSH 操作应用。","已取消")
  }
  function current() {
    const t=task
    if(t && !t.controller && (now()<t.at || now()-t.at>=120000)) finish(t,"电脑操作确认已过期，没有执行。","确认已过期")
    return task
  }
  async function dispatch(t) {
    const name=t.spec.app.name
    const signal=t.controller.signal
    const live=()=>task===t && !signal.aborted && valid()
    try {
      const ready=await systemReport(ctx)
      if(!live()) throw Error()
      if(!ready.ready) {
        log("[degraded] computer permissions unavailable")
        finish(t,ready.text,"尚未执行")
        return
      }
      const status=await run({ctx,home:home(),spec:t.spec,sessionId:t.sessionId,signal,valid:live,
        onSelect:()=>{t.selecting=true},log})
      if(!live() || (status!=="running" && !(t.spec.kind==="status" && status==="stopped"))) throw Error()
      log("[computer] verified "+status)
      finish(t,name+(status==="running" ? "正在运行。" : "没有在运行。"))
    } catch {
      log("[degraded] computer operation "+(signal.aborted?"stopped":"unverified"))
      finish(t,(t.timeout?"这次电脑操作等待超时，已停止。":signal.aborted?"已停止等待。":"没能从 DSH 核实结果。")+
        (t.selecting?"请核对"+name+"的实际状态，我不会重试。":"没有发出启动应用的指令。"),t.timeout?"已超时":signal.aborted?"已停止等待":"未核实")
    }
  }
  return {
    request(spec,key) {
      if(!valid() || current() || last?.pending || typeof key!=="string" || !key || key.length>96 || used.has(key) ||
          !apps.includes(spec.app) || !["status","open"].includes(spec.kind)) return false
      used.add(key)
      const label=spec.kind==="open" ? "打开"+spec.app.name+"并核对运行状态，可能在后台启动" :
        "只查"+spec.app.name+"是否在运行，不启动应用"
      const t=task={spec,label,ticket:randomUUID(),at:now()}
      t.timer=setTimeout(()=>finish(t,"电脑操作确认已过期，没有执行。","确认已过期"),120000)
      t.timer.unref()
      return true
    },
    progress(){
      const t=current()
      if(!valid()) return ""
      if(!t) return last?.pending ? "电脑操作有一条回执待汇报。" : ""
      if(!t.controller) return "电脑操作还在等你确认，没有执行。"
      if(t.controller.signal.aborted) return "已申请停止电脑操作，还没收到 DSH 回执。"
      return t.selecting ? "电脑操作正在等待 DSH 返回，可以查看原生授权。" : "电脑操作还在处理中，尚未核实结果。"
    },
    recall(progressOnly=false){
      const progress=this.progress()
      if(progress && (progressOnly || !last?.pending)) return progress
      if(!last || !valid()) return "本次窗口里没有可核对的电脑操作记录。"
      if(progressOnly) return "上次电脑操作"+last.phase+"，已汇报。"
      last.pending=false
      return "上次「"+last.app+"」的回执是「"+last.text+"」没有重新操作。"
    },
    flush(ready){
      if(!ready || !last?.pending || !valid()) return false
      last.pending=false
      emit("assistant",last.text)
      return true
    },
    view(){
      const t=current()
      if(!t || !valid()) return null
      return {ticket:t.ticket,label:t.label,running:Boolean(t.controller),
        ...(t.selecting ? {sessionId:t.sessionId} : {})}
    },
    decide(choice) {
      const t=current()
      if(!t || !valid() || choice?.ticket!==t.ticket) return false
      if(choice.decision==="deny") {
        if(t.controller?.signal.aborted) return false
        cancel(t)
        return true
      }
      if(choice.decision!=="approve" || t.controller) return false
      clearTimeout(t.timer)
      t.ticket=randomUUID()
      t.controller=new AbortController()
      t.sessionId="yunxi-computer-"+randomUUID()
      t.timer=setTimeout(()=>{
        if(task!==t || t.controller.signal.aborted) return
        t.timeout=true
        cancel(t)
      },120000)
      t.timer.unref()
      log("[computer] confirmed once "+t.spec.kind)
      void dispatch(t)
      return true
    },
    stop() {
      last=null
      if(task) {
        clearTimeout(task.timer)
        task.controller?.abort()
        task=null
      }
    },
  }
}
