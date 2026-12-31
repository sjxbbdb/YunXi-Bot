// Only identify a candidate in the current work context. No paths, private
// text, previous worker output or new read capability belong to a short reply.
import { parseNumber } from "./receipts.js"
import { limits, title } from "./work-source.js"

const row =
  /^(?:那|那么)?(?:这份清单的?|同一份清单的?)?(?:第([一二三四五六七八九十两0-9]+)|(下一))[件项个条](?:的|一共|总共)?(.*?)(?:呢|呀|啊|吧|来着)?$/
const field =
  /^(?:有多少个?|几个|有几个|一共多少|数量|编号|货号|品名|名字|叫什么|是什么|还有几个|有几件|多少件|是哪一个|是哪份清单|哪份清单|来源)(?:是|有)?(?:多少|什么|几个)?$/
const request =
  /^(?:云熙)?(?:那)?(?:麻烦|请)?你?(?:帮我|给我|替我)?(?:接着|继续|再|重新|改)?(?:查一下|查查|查询|查|核对一下|核对)/
const repeat =
  /^(?:(?:上次|刚才|刚刚|这次|那个|那次|那项)(?:的|查的)?(?:查询|任务|清单|那一项|那项|那件))?(?:重试|再试一次|重新查|再查一次|重新查一下|再查一遍)(?:吧)?$/
const yes =
  /^(?:好啊?|好的|行|嗯嗯?|对|可以)?(?:那就|那|就)?(?:帮我)?(?:查吧|查一下吧|查一下|查查吧|重新查吧|查一查吧)$/
const no = /^(?:算了|算了吧|不了|不查了?|别查了?|先别查了?|不用查了?|取消|取消查询|取消吧)$/

// Only canonical item labels created at dispatch can identify an interrupted
// read. A label can name a candidate, never prove a fact or authorize a read.
function targetOf(r) {
  if (r?.fact?.row) {
    const { name, ordinal, hash } = r.fact
    return { name, ordinal, hash }
  }
  if (!r?.workId || r.kind || r.fact) return null
  const m = /^(.+\.json) 第 ([1-9][0-9]{0,3}) 项$/i.exec(r.label)
  if (!m || !title.test(m[1]) || Number(m[2]) > limits.maxRows) return null
  return { name: m[1], ordinal: Number(m[2]) }
}

export function listTurn(text, { subject, menu, pending, workContext }) {
  if (text.length > 96 || /[\r\n]/.test(text)) return null
  const q = text
    .trim()
    .replace(/[，, 　]/gu, "")
    .replace(/[。！!？?~～]+$/u, "")
  const question = /[？?]/.test(text)
  if (pending && no.test(q)) return { decline: true }
  if (yes.test(q) && (pending || /查吧|查一下吧/.test(q))) {
    if (!pending) return { error: "刚才没有待确认的清单查询。请再说一下清单名和序号。" }
    if (question) return { error: "我还没查。确定要查的话，请回「查吧」。" }
    return { read: pending }
  }
  const retry = repeat.test(q)
  if (retry && /^(?:重试|再试一次)吧?$/.test(q) && !workContext) return null
  const command = request.exec(q)
  const m = retry ? null : row.exec(q.slice(command?.[0].length ?? 0))
  if (!retry && (!m || (m[3] && !field.test(m[3])))) return null
  if (!retry && !command && !m[3] && !/[呢呀啊？?]|清单/.test(text)) return null
  if (menu) return { error: "刚才列了几次查询。你说的是哪一次？请先选一条记录。" }
  const target = targetOf(subject)
  if (!target) {
    if (retry && subject && (subject.status !== "done" || /查询|任务|清单/.test(q)))
      return { error: "我不能从这次记录里确定要重查的清单。请重新说出完整的查询内容。" }
    return null
  }
  if (retry) return { offer: target, retry: true }
  const ordinal = m[2] ? target.ordinal + 1 : parseNumber(m[1])
  if (!Number.isSafeInteger(ordinal) || ordinal < 1 || ordinal > limits.maxRows)
    return { error: "请告诉我清单里有效的序号。" }
  const next = { ...target, ordinal }
  if (command) {
    const explicit = !question && (workContext || /接着|继续|清单/.test(q))
    if (explicit && subject.fact?.row) return { read: next }
    return { offer: next, retry: ordinal === target.ordinal }
  }
  if (ordinal === target.ordinal) return { field: m[3] || "是什么" }
  return { offer: next }
}
