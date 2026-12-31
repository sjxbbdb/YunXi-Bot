// A work request identifies one shared file and one column locally. Only
// recognized numeric language goes to the planner; no filename, column,
// row values, chat, or free-form trailing instructions cross that boundary.
import { title, parseNumber } from "./work-source.js"

const operations = {
  lt: "低于 小于 少于 不足 不满 不到 没到 没满 低过 还不到 还不够",
  le: "不超过 不高于 至多 最多只有 小于等于 不大于 小于或等于",
  gt: "高于 大于 多于 超过 超出 大过 高过",
  ge: "不低于 不少于 不小于 至少 大于等于 大于或等于 起码",
  eq: "等于 正好是 恰好是 刚好是 正好 刚好 为",
  ne: "不等于",
}
const directions = {
  asc: "从小到大 从少到多 从低到高 由低到高 由小到大 由少到多 由短到长 升序 最少 最低 最小 最短 最便宜",
  desc: "从大到小 从多到少 从高到低 由高到低 由大到小 由多到少 由长到短 降序 最多 最高 最大 最长 最贵",
}
const inquiry =
  "总和 总数 总量 总计 小计 合起来 加起来 加一块 加到一起 合计 一共有 总共 共计 求和 平均值 平均数 均值 平均 多少 哪些 哪几种 哪几项 哪一项 哪项 哪几条 哪几个 几条 几种 几项 排序 排个序 排一下 列出来 列一下 列出 挑出来 挑出 找出来 找出 筛出来 筛出 排一排 有几个"
const particles =
  "里 里面 中 的 这列 这一列 一列 这一栏 这栏 一栏 每条 每项 分别 分别是 是 有 还有 下 个 件 项 条 种 行 台 套 次 分 秒 分钟 小时 元 块 支 颗 毫安 毫秒 毫瓦 克 千克 米 点 一共 都 有哪些 和 并且 而且 且 同时 再 然后 并 只要 只看 只取 只留 先看 只 列 排 取 看 前 后 按 按照 帮我 算一下 算算 算出 统计一下 统计 看看 一下 挑 挑出 了 还 剩 剩下 还剩 能 一起 共 总共 是 节 剩余 数量 库存 不够 要 这些 那些 这里 涉及 数据 各 这几项 它们 吗 呢 吧 啊 呀 来着"
const wordbook = new Map()
for (const [kind, words] of Object.entries({
  other: particles,
  query: inquiry,
  ...operations,
  ...directions,
}))
  for (const word of words.split(" ")) wordbook.set(word, kind)
const words = [...wordbook.keys()].sort((a, b) => b.length - a.length)
const numeric = /^(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,3})?|^[一二三四五六七八九十两]{1,3}/
const verb =
  /^(?:云熙[，, ]*)?(?:麻烦|请)?你?(?:再|接着|继续)?(?:帮我|给我|帮忙|替我)?(?:再|重新)?(?:查看|查查|查询|查|看看|看|核对|数数|数|读|计算|算算|算|统计|分析|筛选|筛一下|找出|挑出|找找|找|把|从|在)(?:一下)?(?:[，, ]*从)?\s*/
const nm = /^(?:《([^》]+)》|「([^」]+)」|“([^”]+)”|([\p{L}\p{N}_.-]+?\.json))([\s\S]*)$/iu
const field =
  /^(?:里(?:面)?|中)?的?(?:[，,])?(?:按|把)?(?:「([^」]+)」|『([^』]+)』|“([^”]+)”|((?:耗时|用时|时长|工时|电流|功耗|电压|温度|单价|金额|成本|重量|得分|库存|数量)))/u
const hint =
  "请指定一个数值列和筛选或统计要求，例如「帮我算算《库存.json》里低于 10 件的合计有多少」。这次还没查。"
export const usableColumn = (s) =>
  typeof s === "string" &&
  s.length <= 32 &&
  /^[\p{L}][\p{L}\p{N}_（）()-]{0,23}$/u.test(s) &&
  !/电话|地址|手机|账号|密码|凭证|证件|身份|令牌|住址|密钥|联系|健康|病|银行卡|号码|生日|编号|编码|姓名|patient|phone|token|secret|key|password|email|^id$|^code$|sku/i.test(
    s,
  )
const invalid = () => ({ error: hint })
const simple = (v) => Object.hasOwn(operations, v)
export const validPredicate = ([op, n]) =>
  simple(op) &&
  typeof n === "number" &&
  Number.isFinite(n) &&
  !Object.is(n, -0) &&
  n >= 0 &&
  n < 1e9 &&
  Math.round(n * 1000) / 1000 === n

// Tokenize the complete remainder. Unknown words and additional actions
// cannot be silently discarded. Punctuation may not join two numbers.
function tokenize(s) {
  const tokens = []
  while (s) {
    const sep = /^[ ，,　]+/.exec(s)
    if (sep) {
      s = s.slice(sep[0].length)
      continue
    }
    const number = numeric.exec(s)?.[0]
    const word = words.find((v) => s.startsWith(v))
    if (word && (!number || word.length > number.length)) {
      tokens.push({ word, kind: wordbook.get(word) })
      s = s.slice(word.length)
    } else if (number) {
      if (/^0[0-9]/.test(s) || tokens.at(-1)?.kind === "number") return null
      const value = /^\d/.test(number) ? Number(number) : parseNumber(number)
      if (!Number.isFinite(value)) return null
      tokens.push({ word: String(value), kind: "number", value })
      s = s.slice(number.length)
    } else return null
  }
  return tokens
}
const reference =
  /^(?:那就|那|这次)?(?:请|帮我)?(?:改成|改为|改按|换成查|换成看|换成|改查|只看|改看|再看看|再查一下|只算|只统计)[，, ]*/
const skip = /^[。？?！!，, 　]+|[。？?！!，, 　]+$/gu
export function tableRequest(text, previous) {
  const command = verb.exec(text)
  const match = nm.exec(text.slice(command?.[0].length ?? 0))
  const name = match?.slice(1, 5).find(Boolean)
  let rest, scope
  if (name && /\.json$/i.test(name)) {
    rest = match[5]
    if (/第\s*[0-9零一二三四五六七八九十百两]+\s*(?:件|项|个|条|行|种)/.test(rest)) return null
    if (!command && (match[4] || !/[？?]|多少|哪些|哪几|几条|几个|几项|合计|总数|平均/.test(rest)))
      return null
    if (!title.test(name) || name.length > 96 || !rest.trim() || /[\r\n]/.test(text) || text.length > 180)
      return invalid()
    rest = rest.trim().replace(skip, "")
    const col = field.exec(rest)
    const selected = col?.slice(1).find(Boolean)
    if (col) rest = rest.slice(col[0].length)
    const column = selected && !["库存", "数量"].includes(selected) ? selected : "数量"
    if (!usableColumn(column)) return invalid()
    scope = { name, column }
  } else {
    if (!previous || !reference.test(text)) return null
    rest = text.replace(reference, "").replace(skip, "")
    if (
      !/\d|[一二三四五六七八九十两]|升序|降序|从[高低大小多少]到|由[高低大小多少]到|总和|合计|平均|最少|最多/.test(
        rest,
      ) ||
      /天|点钟|分钟后|提醒|日程|日历|时间段|小时后|第.+[件项行条]|文档|待办/.test(rest)
    )
      return null
    if (text.length > 128 || /[\r\n]/.test(text)) return invalid()
    scope = { name: previous.name, column: previous.column, original: previous.hash }
    // Repeating a bare threshold never changes the operator or ordering.
    const n =
      /^([0-9]{1,9}(?:\.[0-9]{1,3})?|[一二三四五六七八九十两]{1,3})(?:件|个|元|秒|分钟|小时)?(?:呢|吧)?$/.exec(
        rest,
      )
    if (n && previous.plan.where.length === 1) {
      const op = previous.plan.where[0][0]
      rest =
        operations[op].split(" ")[0] +
        n[1] +
        "的合计" +
        (previous.plan.order === "asc" ? "升序" : previous.plan.order === "desc" ? "降序" : "") +
        (previous.plan.take ? "前" + previous.plan.take + "项" : "")
    } else if (n) return invalid()
    else {
      // Reordering a verified selection or editing its size is not an
      // instruction to discard filters or widen the selection.
      const edit = tokenize(rest)
      const direction = edit?.some((t) => Object.hasOwn(directions, t.kind))
      const rank =
        edit?.some((t) => t.word === "前") ||
        (edit?.some((t) => /^最/.test(t.word)) && edit?.some((t) => t.kind === "number"))
      if (edit && (direction || rank) && !edit.some((t) => simple(t.kind))) {
        const inherited = previous.plan.where.map(([op, x]) => operations[op].split(" ")[0] + x)
        const order =
          direction || previous.plan.order === "source" ? "" : directions[previous.plan.order].split(" ")[0]
        const top = rank || !previous.plan.take ? "" : "取前" + previous.plan.take + "项"
        rest = [...inherited, order, rest, top].filter(Boolean).join("，")
      }
    }
  }
  const tokens = tokenize(rest)
  if (!tokens?.length || !tokens.some((t) => t.kind !== "other" && t.kind !== "number")) {
    if (scope.original && !/库存|数量|[高低多少大小]于|超过|不足|合计|升序|降序/.test(rest)) return null
    return invalid()
  }
  const bounds = tokens.filter((t) => simple(t.kind))
  const ranks = tokens.filter((t, i) => t.kind === "number" && !simple(tokens[i - 1]?.kind))
  const orders = new Set(tokens.filter((t) => Object.hasOwn(directions, t.kind)).map((t) => t.kind))
  // A conjunction is the only supported two-bound plan. Reject disjoint
  // groups, missing operands and mixed ordering before accepting a file.
  if (
    orders.size > 1 ||
    bounds.length > 2 ||
    (bounds.length === 2 && tokens.some((t) => t.word === "和")) ||
    bounds.some((t) => tokens[tokens.indexOf(t) + 1]?.kind !== "number") ||
    tokens.some((t) => t.word === "后" || t.word === "不够") ||
    ranks.length > 1 ||
    ranks.some((t) => !Number.isInteger(t.value) || t.value < 1 || t.value > 100) ||
    (tokens.some((t) => t.word === "前") && !ranks.length)
  )
    return invalid()
  return { ...scope, tokens }
}

export function assignment(tokens) {
  return (
    "先调用 yunxi_read_record 一次核对已授权的单列数据规模。只制定数值筛选方案，计算在本机执行。" +
    "工具返回 rows 为总行数，scale 为小数位数。只返回一行 JSON，严格四个键：" +
    'rows 原总行数；where 为条件数组，无条件用 []，每条为 ["lt",10] 这样的二元数组，按原句顺序，全部同时满足。' +
    'lt 小于，le 小于等于，gt 大于，ge 大于等于，eq 等于，ne 不等于。order 只能是 "asc" 升序、"desc" 降序、"source" 原序。' +
    "take 只在明确前几项或最多最少的几项时取该项数，否则为 0（全部）。先筛选，再排序，再取前几项。单独问最大最小且没说几项时 take 为 0。" +
    "不添加任何条件。无法表达就回复 {}。本次要求：" +
    tokens.map((t) => t.word).join("")
  )
}

// A model chooses a plan, not a file or permission. Check every literal and
// ordering cue; a missing bound must never mean 'all rows'.
export function checkedPlan(proposal, request, rows) {
  if (!validPlan(proposal) || proposal.rows !== rows) return null
  const { tokens } = request
  const count = tokens.filter((t) => t.kind === "number")
  const where = tokens.filter((t) => simple(t.kind))
  if (
    count.length !== proposal.where.length + Number(proposal.take > 0) ||
    where.length !== proposal.where.length
  )
    return null
  const order = new Set(tokens.filter((t) => Object.hasOwn(directions, t.kind)).map((t) => t.kind))
  if (order.size > 1 || (order.size ? !order.has(proposal.order) : proposal.order !== "source")) return null
  for (const [i, t] of where.entries()) {
    const value = tokens[tokens.indexOf(t) + 1]?.value
    if (proposal.where[i][0] !== t.kind || proposal.where[i][1] !== value) return null
  }
  const extra = count.filter((t) => !simple(tokens[tokens.indexOf(t) - 1]?.kind))
  if (extra.length) {
    const index = tokens.indexOf(extra[0])
    if (
      extra.length !== 1 ||
      extra[0].value !== proposal.take ||
      !(
        tokens[index - 1]?.word === "前" ||
        tokens.slice(Math.max(0, index - 3), index).some((t) => /^最/.test(t.word))
      )
    )
      return null
  }
  if (tokens.some((t) => t.word === "前") && !proposal.take) return null
  return { rows, where: proposal.where, order: proposal.order, take: proposal.take }
}

export function validPlan(v) {
  return (
    !!v &&
    typeof v === "object" &&
    !Array.isArray(v) &&
    Object.keys(v).sort().join(",") === "order,rows,take,where" &&
    Number.isInteger(v.rows) &&
    v.rows > 0 &&
    v.rows <= 2000 &&
    Array.isArray(v.where) &&
    v.where.length <= 2 &&
    v.where.every(
      (p) => Array.isArray(p) && p.length === 2 && typeof p[0] === "string" && validPredicate(p),
    ) &&
    ["asc", "desc", "source"].includes(v.order) &&
    Number.isInteger(v.take) &&
    !Object.is(v.take, -0) &&
    v.take >= 0 &&
    v.take <= 100
  )
}
