// Stdio only. The local panel harness owns the user interaction, never the model.
import {createInterface} from "node:readline"
import {createPanel} from "./panel.mjs"
import {performance} from "node:perf_hooks"
const [book,provider,...more]=process.argv.slice(2)
if(!/^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$/.test(book)||!["offline","openai"].includes(provider)||more.length)
  throw Error('Invalid trial')
process.env.YUNXI_ISOLATED_PROVIDER=provider
const panel=createPanel({book})
const input=createInterface({input:process.stdin})
const mapAction={remember:'add',correct:'revise',forget:'trash'}
let pending=null
const err=error=>({ok:false,error,degraded:true})
async function dispatch(request){
  const start=performance.now()
  if(request.session!=='ui')return err('会话不匹配。')
  const op=request.op
  const prev=await panel.state()
  let state
  if(op==="chat" && typeof request.text==='string' && !pending && !request.token){
    state=await panel.send(request.text)
  }else if((op==="approve"||op==="deny") && pending && pending===request.token && !request.text){
    pending=null
    state=await panel.decision(request.token,op)
  }else return err('本次请求和待确认内容不一致。')
  if(!state.connected||!state.accepted)return err('请求未完成，请核对连接和待确认内容。')
  const worker=state.worker?.status==='running'
  if(worker)state=await panel.workResult()
  const row=state.messages.at(-1)
  if(!row||row.role!=='assistant'||row.id===prev.messages.at(-1)?.id)return err('没有取得经过确认的新回复。')
  const card=state.memoryReview
  pending=card?.ticket||null
  const measure=state.measurement
  const changed=measure && JSON.stringify(measure)!==JSON.stringify(prev.measurement)
  if(changed && measure.degraded && measure.route==='error')return err('记忆后端未完成请求，未确认结果。')
  return {ok:true,reply:(worker?'【模拟只读任务】':'')+row.text,
    pending:card?{token:pending,action:mapAction[card.action]||card.action,before:card.before,after:card.after}:null,
    route:worker?'worker':changed?measure.route:'panel',calls:changed?measure.calls:0,
    ms:Math.round((performance.now()-start)*100)/100}
}
try{
  for await(const line of input){
    let out
    try{out=await dispatch(JSON.parse(line))}catch{out=err('实验请求失败，请核对当前状态。')}
    process.stdout.write(JSON.stringify(out)+'\n')
  }
}finally{panel.close()}
