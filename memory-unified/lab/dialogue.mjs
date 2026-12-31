import {createPanel} from '../bridge/panel.mjs'
import assert from 'node:assert/strict'
import {randomUUID} from 'node:crypto'
const book='flow'+randomUUID().slice(0,12)
const cloud=process.env.YUNXI_ISOLATED_PROVIDER==='openai'
const start=performance.now()
let panel=createPanel({book})
let tests=0, bad=0
async function turn(text,approve='',expect=null,deny=null) {
  const now=performance.now()
  let state=await panel.send(text)
  let reply=state.messages.at(-1)?.text ?? ''
  const row={text,reply,...state.measurement,total:Math.round(performance.now()-now),card:state.memoryReview?.action}
  const failures=[]
  if(!state.measurement?.route||state.measurement.degraded||reply.includes('请求未获确认'))failures.push('backend unavailable')
  if(!state.accepted||!state.connected||state.identityLoaded)failures.push('entry')
  if(approve){
    if(!state.memoryReview || state.memoryReview.action!==approve)failures.push('wrong action')
    else {
      const token=state.memoryReview.ticket
      state=await panel.decision(token,'approve')
      row.after=state.messages.at(-1)?.text
      if(!state.accepted || state.memoryReview || state.measurement.route!=='committed')failures.push('commit')
      const repeated=await panel.decision(token,'approve')
      if(repeated.accepted)failures.push('reused token')
    }
  }else if(state.memoryReview){
    failures.push('unexpected proposal')
    await panel.decision(state.memoryReview.ticket,'deny')
  }
  if(expect&&!expect.test(reply))failures.push('expected detail missing')
  if(deny&&deny.test(reply))failures.push('prohibited detail')
  if(state.measurement?.degraded)failures.push('degraded')
  tests++;if(failures.length)bad++
  console.log(JSON.stringify({...row,failures}))
  return !failures.length
}
try {
  await turn('记住，我的露营灯放在玄关的红箱子里。','remember')
  await turn('我之前把露营灯放在哪了？','',/红箱/)
  await turn('更正 #1 我的露营灯放在书房的蓝柜子里。','correct')
  await turn('露营灯现在放在哪儿来着？','',/蓝柜/,/红箱/)
  await turn('原话 #1','',/蓝柜/,/红箱/)
  await turn('整理记忆','',/蓝柜/,/红箱/)
  await turn('别主动提 #1','mute')
  await turn('我在收拾周末露营的东西，灯还没装包。','',null,/红箱|蓝柜/)
  await turn('查 #1','',/蓝柜/)
  await turn('允许提及 #1','unmute')
  await turn('移到回收站 #1','trash')
  await turn('回收站','',/蓝柜/)
  await turn('恢复 #1','restore')
  panel.close(); panel=createPanel({book})
  await turn('我的露营灯放在哪儿来着？','',/蓝柜/,/红箱/)
  await turn('忘掉 #1','redact')
  await turn('我那盏露营灯上次收在哪儿了？','',null,/蓝柜|红箱/)
  await turn('整理记忆','',null,/蓝柜|红箱/)
  await turn('我平时喝拿铁只加燕麦奶。','remember')
  await turn('早上好呀。','',null,/燕麦奶|露营灯/)
  await turn('我平时喝拿铁加什么？','',/燕麦奶/)
  await turn('把“我喝拿铁”翻译成英文。','',null,/燕麦奶/)
  await turn('记住，我家那只老金毛腿脚不好，下楼只能坐电梯。','remember')
  await turn('正准备带家里那只老金毛下楼，走楼梯会快点吧？','',cloud?/电梯/:null,/燕麦奶|蓝柜/)
  await turn('今天谁也不想理。','',null,/燕麦奶|老金毛|蓝柜/)
  const job=await panel.send('帮我查一下库存.json 里第二件是什么')
  const result=await panel.workResult()
  assert(job.accepted)
  assert(result.messages.some(r=>r.text.includes('演示笔')))
  console.log(JSON.stringify({book,tests,bad,cloud,worker:true,wall_ms:Math.round(performance.now()-start)}))
  if(bad)process.exitCode=1
}finally{panel.close()}
