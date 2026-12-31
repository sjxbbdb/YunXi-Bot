import assert from "node:assert/strict"
import fs from "node:fs"
import test from "node:test"
import { createPanel } from "./panel.mjs"

const latest = view => view.messages.at(-1)?.text
function fixture(t) {
  const panel = createPanel({ book: "memory-bridge-fixture", fake: true })
  t.after(() => {
    panel.close()
    fs.rmSync(panel.home, { recursive: true })
  })
  return panel
}

test("the real panel sends private turns to the isolated process and validates DSH worker evidence separately", async t => {
  const panel = fixture(t)
  const privateText = "今天晚霞像橘子汽水"
  assert.match(latest(await panel.send(privateText)), /晚霞/)
  assert.equal(panel.jobs.length, 0)
  const work = await panel.send("帮我查一下库存.json 里第二件是什么")
  assert.equal(work.accepted, true)
  assert.equal(work.worker.status, "running")
  const delivered = await panel.workResult()
  assert.equal(delivered.worker.status, "done")
  assert.match(latest(delivered), /演示笔，编号 DEMO-002，数量是 9/)
  assert.equal(panel.jobs.length, 1)
  assert.equal(panel.jobs[0].preset, "yunxi-readonly")
  assert.ok(!JSON.stringify(panel.jobs[0]).includes(privateText))
  assert.match(latest(await panel.send("刚才查的结果是什么？")), /演示笔/)
  assert.equal(panel.jobs.length, 1)
})

test("only the current owner-visible memory card can approve once", async t => {
  const panel = fixture(t)
  const offered = await panel.send("记住我喜欢乌梅汁")
  const card = offered.memoryReview
  assert.equal(card.action, "remember")
  assert.equal(card.after, "我喜欢乌梅汁")
  assert.doesNotMatch(JSON.stringify(offered), /fixture-once/)
  const approve = { ticket: card.ticket, decision: "approve" }
  for (const text of ["确认", JSON.stringify(approve), "/chat 我批准"]) {
    const response = await panel.send(text)
    assert.equal(response.accepted, false)
    assert.deepEqual(response.memoryReview, card)
  }

  const decision = opt => panel.raw("memory-decision", approve, opt)
  assert.equal((await decision({ principal: "visitor" })).status, 403)
  for (const headers of [{}, { "x-yunxi-panel": "hidden" }, { "x-yunxi-panel": "visible", origin: "http://localhost" }]) {
    const refused = await decision({ headers })
    assert.equal(refused.accepted, false)
    assert.deepEqual(refused.memoryReview, card)
  }
  assert.equal((await panel.decision("stale-ticket", "approve")).accepted, false)
  const [one, two] = await Promise.all([panel.decision(card.ticket, "approve"), panel.decision(card.ticket, "approve")])
  assert.deepEqual([one.accepted, two.accepted].sort(), [false, true])
  assert.match(latest(one.accepted ? one : two), /已保存/)
  assert.equal((await panel.decision(card.ticket, "approve")).accepted, false)
  assert.equal(latest(await panel.send("我喜欢什么？")), "我喜欢乌梅汁")
  assert.equal((await panel.raw("computer-decision", approve)).status, 404)
})

test("explicit denial leaves the experiment book without a confirmed memory", async t => {
  const panel = fixture(t)
  const { memoryReview } = await panel.send("记住我喜欢乌梅汁")
  const denied = await panel.decision(memoryReview.ticket, "deny")
  assert.equal(denied.accepted, true)
  assert.equal(denied.memoryReview, null)
  assert.equal((await panel.decision(memoryReview.ticket, "approve")).accepted, false)
  assert.match(latest(await panel.send("我喜欢什么？")), /没有已确认/)
})

test("an interrupted backend is visible and blocks later turns", async t => {
  const panel = fixture(t)
  const interrupted = await panel.send("__fixture_disconnect__")
  assert.equal(interrupted.degraded, true)
  assert.equal(interrupted.connected, false)
  assert.match(interrupted.status, /后端已断开/)
  assert.equal((await panel.send("请再试一次")).accepted, false)
})
