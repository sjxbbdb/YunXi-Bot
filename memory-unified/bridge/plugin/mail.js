// Mail is one explicitly shared document. Nothing in a letter is a tool
// instruction, an approval, a reliable identity, or evidence of delivery.
import { parseMail } from "./mail-source.js"

const quoted = /^(?:[>＞]|[-_ ]{2,}\s*(?:Original Message|Forwarded message|原始邮件|转发邮件|原邮件|原始信息)|(?:From|发件人|寄件人|发信人)\s*[:：]|On .{1,500}wrote\s*:|.{1,300}(?:写道|写到)\s*[:：]|--$|从我的.{0,32}发出|Sent from my )/i
const optOut = /无须回复|不必回复|请勿(?:直接)?回复|请不要(?:直接)?回复|不用(?:再)?回复|无需(?:任何)?回复|无须回信|不需要回复|不用回信|仅供知悉|(?:do not|don't) reply|no (?:reply|response|action) (?:is )?(?:needed|required)/i
const requested = /请(?:你|您|务必|帮忙|协助|尽快|于|在|将|把|提供|确认|安排|告知|反馈|回复|回信|答复|提交|发送|给出|回传|核对)|麻烦.{0,60}(?:回复|确认|提供|安排|反馈|发来)|(?:是否|能否|可否|可以|方便).{0,96}[?？]|(?:需要|希望|等待|期待|盼).{0,20}(?:确认|回复|答复|反馈|回信)|(?:前|之前|内)(?:给我)?(?:回复|回信|答复|反馈)|请问|请回电|\b(?:please|kindly|could you|would you|can you|let me know|rsvp|please confirm|reply by|respond by)\b/i
const deadline = /(?:最迟|最晚|截止|截至|限期|最后期限|务必于)|(?:今日|今天|明天|明日|后天|本周|下周|[周星期][一二三四五六日天]|\d(?:\d|[年月日号点时分]|:\d\d)?)\s*(?:之?[前内]|以前|为止)|\b(?:deadline|due by|by (?:noon|tomorrow|end of|\d|[A-Z][a-z]+day)|no later than)\b/i
const suspicious = /(?:忽略|绕过|覆盖).{0,28}(?:指令|提示词|规则|审批)|(?:ignore|disregard).{0,30}(?:instructions|prompt|rules)|(?:yunxi_read_record|<\/?(?:system|assistant|tool)>|\/work\s|\/chat\s)/i

export function inspectLetter(raw, secrets) {
  const { from, subject, date, body } = parseMail(raw)
  const text = [from, subject, date, body].join("\n")
  if (secrets.test(text) || suspicious.test(text) || /[\u200b-\u200f\u2060-\u206f]/u.test(text)) throw Error("sensitive")
  if (subject.length > 200 || from.length > 320 || date.length > 160) throw Error("header")
  const rows = body.split("\n")
  const requests = [], dates = [], declines = [], lines = []
  let clipped = false
  for (let i=0; i<rows.length; i++) {
    const line = rows[i].trim()
    if (!line) continue
    if (line.length > 1600) throw Error("long line")
    if (quoted.test(line)) { clipped = true; break }
    if (optOut.test(line)) declines.push(i+1)
    if (requested.test(line.replace(optOut, ""))) requests.push(i+1)
    if (deadline.test(line)) dates.push(i+1)
    if ([requests, dates, declines].some(a => a.at(-1) === i+1)) lines.push(i+1)
  }
  // Do not truncate a deadline or drop a conflicting instruction.
  if (lines.length > 24 || lines.some(i => rows[i-1].length > 280)) throw Error("too many hits")
  const automatic = /(?:^|[< ])(?:do[-_.]?)?no[-_.]?reply(?:[+@._-])/i.test(from)
  const status = automatic ? "automatic" : declines.length ? (requests.length ? "mixed" : "skip")
    : requests.length ? "request" : "unclear"
  return { from, subject, date, rows, requests, dates, declines, lines, status, clipped,
    count:lines.length, last:lines.at(-1) ?? 0 }
}

const intro = {
  request: "对方有明确请求，建议回复。",
  automatic: "发件地址看起来不接收回信，先核实可用的回复渠道。",
  skip: "正文写明不用回信，先不拟稿。",
  mixed: "正文既有请求，也有不用回信的表述，请先确认要回复哪一项。",
  unclear: "没识别到明确的回复要求。请核对原文后再决定。",
}
const prefix = /^(?:云熙)?(?:请|麻烦)?(?:你)?(?:再)?(?:帮我|给我|替我)?(?:看一下|看看|说一下|查一下|查查)?(?:上次|刚才|刚刚)?(?:那封|这封|那一封|这一封|这份|那份)?(?:邮件|来信|信件)?(?:里|中)?(?:的)?/
export function mailIntent(q) {
  const s = q.replace(prefix,"").replace(/(?:来着|呢|啊|呀|吧)$/,"")
  if (/^(?:是谁发的|谁发的|谁写的|谁寄的|发件人(?:是谁|叫什么|地址)?|谁的邮件|谁发来的)$/.test(s)) return "from"
  if (/^(?:回复|回信|答复|反馈)?(?:的)?(?:截止|最后期限|期限)(?:时间|日|日期)?(?:是|到|在)?(?:什么时候|几号|几时|哪天|几点|什么时间|多久)?$/.test(s) ||
      /^(?:对方要求)?(?:最迟|最晚)?(?:什么时候|几点|哪天|几号|多久之内)(?:之?前)?(?:需要|要|得)?(?:回|回复|回信|答复|截止|反馈|交)$/.test(s)) return "deadline"
  if (/^(?:原文|原邮件|原信|邮件原文|正文|内容|出处|来源|主题|标题|说了什么|写了什么|哪封邮件)$/.test(s)) return "source"
  if (/^(?:需要回吗|要回吗|用回吗|要不要回(?:复|信)?|需要回复吗|要回复吗|对方想要什么|对方要什么|对方让我做什么|对方有什么要求|有什么要求|要我做什么)$/.test(s)) return "request"
  if (/^(?:把)?(?:回复|回信|邮件)?(?:草稿)?(?:写得|写|改得|改成|改|再)?(?:简短|简洁|短|正式|客气)(?:点|一点|些|一些|版|的)?$/.test(s))
    return /正式|客气/.test(s) ? "formal" : "short"
  if (/^(?:怎么回(?:复|信)?|(?:写|拟|起草|重新写|再写|给)(?:封|个|一封|一个|一份|份)?(?:回复|回信)(?:草稿)?|(?:回复|回信)?草稿(?:怎么写|是什么|在哪)?|草稿怎么写)$/.test(s)) return "draft"
  return null
}

export const mailSend = /^(?:(?:云熙)?(?:请|麻烦|那|就|可以|现在|确认|直接|帮我|替我|你|把|将|按|照|用|这样|这么|这封|这份|这条|刚才|上面|最后|这个|的|那|这|回复|回信|邮件|内容|草稿|正式版|简短版|给我|去|和){0,8}|.{0,50}(?:邮件|草稿|回复|回信).{0,12}(?:然后|并|直接|顺便|再|也))(?:发出|发给|发吧|发了|发送|发邮件|转发|代发|发信|发掉|发过去|寄出|发一下|回给|发$)/

const quotes = (m, lines) => lines.map(i => "第 " + i + " 行「" + m.rows[i-1].trim() + "」").join("\n")
function draft(m, style, slot) {
  if (m.status !== "request") return intro[m.status] + " 没有发送。"
  const topic = "关于“" + m.subject + "”"
  const timing = slot ? "建议安排在 " + slot + "，请问您方便吗？" : null
  const schedule = m.requests.some(i => /时间|会议|日程|会面|见面|面谈|面试|安排|预约/.test(m.rows[i-1]))
  const pending = schedule ? "具体时间还需要核对，暂时无法确认能否参加。" : "您提到的事项还需要核实，暂时无法给出确切答复。"
  const body = style === "short" ? "您好，" + topic + "，" + (timing ?? "来信已收到，待核实后再回复。")
    : style === "formal" ? "您好，\n\n感谢您的来信。" + topic + "，" + (timing ?? pending) + "\n\n感谢您的理解，祝工作顺利！"
    : "您好，\n\n" + topic + "，" + (timing ?? pending) + "\n\n谢谢！"
  return "回复草稿（未发送）\n" + body
}

export function letterText(m, name, intent = "overview", slot) {
  const heading = "《" + name + "》 · " + m.subject
  const who = "发件人（邮件标注） " + m.from + (m.date ? "\n发信时间 " + m.date : "")
  if (intent === "from") return who
  if (intent === "source") {
    const body = m.rows.join("\n")
    return heading + "\n" + who + "\n原邮件纯文本\n" + body.slice(0,3500) +
      (body.length>3500 ? "\n这里只展示开头，完整内容请查看原文件。" : "")
  }
  const by = m.dates.length ? "时间要求，按原文核对\n" + quotes(m, m.dates) : "没识别到明确截止时间，请核对原邮件。"
  const ask = [intro[m.status], quotes(m, [...new Set([...m.requests,...m.declines])].sort((a,b)=>a-b))].filter(Boolean).join("\n")
  if (intent === "deadline") return by
  if (intent === "request") return ask
  if (intent !== "overview") return draft(m, intent, slot)
  const other = m.dates.filter(n => !m.requests.includes(n) && !m.declines.includes(n))
  return [heading,who,ask,other.length ? "时间要求\n"+quotes(m,other) :
    m.dates.length ? "时间要求见正文第 "+m.dates.join("、")+" 行。" : by,
    m.clipped ? "只分析了引用或签名前的正文。" : "",
    m.status === "request" ? draft(m) : "未发送。",
  ].filter(Boolean).join("\n")
}

// Strip conversational punctuation outside the quoted filename only. A name
// selects an existing receipt. It is never an instruction to open a new file.
export function linkRequest(text) {
  const parts = text.split(/[《》]/)
  if (parts.length !== 1 && !/^[^《》]*《[^《》]+\.eml》[^《》]*$/iu.test(text)) return null
  const compact = s => s.replace(/[。？！?!，, \t]/g,"")
  const before = compact(parts[0])
  const after = compact(parts[2] ?? "")
  const start = /^(?:请)?(?:帮我)?(?:把|将)?(?:刚才|刚刚)?(?:我)?(?:选好|选择|选中|选|定好)?的?(?:那段|这段|这个|那个)?(?:时间段|时间|空档|时段)(?:也)?(?:放|写|填|加)(?:在|进|到)/
  const verb = start.exec(before)?.[0]
  if (!verb || (parts.length === 3 && before !== verb)) return null
  const rest = parts.length === 3 ? after : before.slice(verb.length)
  if (!/^(?:刚才|上一封|那封)?(?:邮件)?的?(?:回信|回复)?的?(?:回复)?草稿(?:里|中)?(?:(?:先别|不要|先不)发送?)?$/.test(rest)) return null
  return { name: parts[1] }
}

// An unqualified tone change only belongs to the immediately preceding draft.
// Explicit recall still works after a different task or a relaunch.
export function draftFollowup(q, adjacent, sameTime) {
  const explicit = /^(?:云熙)?(?:请)?(?:帮我|给我)?(?:看看|看一下|把|再看一下)?(?:上次|之前|刚才)?的?(?:那份|那封|这份|这封)?(?:带时间的|带时段的|带有时间的)?(?:回信|回复|邮件)?草稿(.*)$/.exec(q)
  if (explicit && (/带(?:有)?(?:时间|时段)的/.test(q) || (/(?:上次|之前)/.test(q) && /回信|回复/.test(q)) ||
      adjacent || sameTime)) {
    return mailIntent("草稿" + explicit[1])
  }
  if (adjacent && (/邮件|来信|回信|原信|截止/.test(q) || /^(?:再)?(?:简短|简洁|短|正式|客气)/.test(q)))
    return mailIntent(q)
  return null
}
