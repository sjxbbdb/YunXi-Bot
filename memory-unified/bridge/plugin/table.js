// The child sees only the column shape. The host owns the source, checks the
// plan and evaluates it with fixed-point arithmetic, including at display time.
import path from "node:path"
import { decodeShare, shareableName } from "./document.js"
import { readSource, publishList, title, limits, parseNumber } from "./work-source.js"
import { assignment, checkedPlan, usableColumn, validPlan } from "./table-query.js"

const predicates = {
  lt: (a, b) => a < b,
  le: (a, b) => a <= b,
  gt: (a, b) => a > b,
  ge: (a, b) => a >= b,
  eq: (a, b) => a === b,
  ne: (a, b) => a !== b,
}
const signs = { lt: "<", le: "≤", gt: ">", ge: "≥", eq: "=", ne: "≠" }
const integer = (n) => Number.isSafeInteger(n) && n >= 0 && !Object.is(n, -0)
const amount = (n) =>
  typeof n === "number" &&
  Number.isFinite(n) &&
  !Object.is(n, -0) &&
  Math.abs(n) < 1e9 &&
  Math.round(n * 1000) / 1000 === n
const units = (n) => Math.round(n * 1000)
const keys = (obj, fields) =>
  obj &&
  typeof obj === "object" &&
  !Array.isArray(obj) &&
  Object.keys(obj).length === fields.length &&
  fields.every((k) => Object.hasOwn(obj, k))
const quantity = ["qty", "quantity", "count", "数量", "库存"]
const label = /^[\p{L}\p{N} _().（）×+-]{1,24}$/u
const displayName = (s) =>
  typeof s === "string" && label.test(s) && !/\d{8}|密码|私密|令牌|密钥|手机|住址|token|^sk-/i.test(s)

function columnData(home, { name, column }, pinned) {
  if (!usableColumn(column) || !shareableName(name) || !shareableName(column)) throw Error("bad field")
  const { hash, records } = readSource(path.join(home, "work", "inbox"), name, true)
  if (pinned && pinned !== hash) throw Error("different version")
  return project(records, column, hash)
}
function project(records, column, hash) {
  if (!Array.isArray(records) || !records.length || records.length > limits.maxRows)
    throw Error("invalid list")
  let scale = 0
  const data = records.map((r, i) => {
    if (!r || typeof r !== "object" || Array.isArray(r)) throw Error("invalid record")
    const fields = (column === "数量" ? quantity : [column]).filter((k) => Object.hasOwn(r, k))
    if (fields.length !== 1 || !amount(r[fields[0]])) throw Error("invalid metric")
    const value = r[fields[0]]
    if (column === "数量" && value < 0) throw Error("negative quantity")
    scale = Math.max(scale, (String(value).split(".")[1] ?? "").length)
    const names =
      column === "数量"
        ? ["item", "name", "品名", "名称", "物品名", "物品", "商品名称"].filter((k) => Object.hasOwn(r, k))
        : []
    const item = names.length === 1 && displayName(r[names[0]]) ? r[names[0]] : ""
    return [i + 1, value, item]
  })
  return { hash, data, shape: { rows: data.length, scale } }
}

function evaluate(source, plan) {
  const found = source.data.filter(([, n]) => plan.where.every(([op, x]) => predicates[op](n, x)))
  const sign = plan.order === "desc" ? -1 : 1
  if (plan.order !== "source") found.sort((a, b) => sign * (a[1] - b[1]) || a[0] - b[0])
  const result = plan.take ? found.slice(0, plan.take) : found
  const sum = result.reduce((n, r) => n + units(r[1]), 0)
  if (!Number.isSafeInteger(sum)) throw Error("overflow")
  return { matched: found.length, count: result.length, sum, sample: result.slice(0, 5) }
}

// A file selection is only a draft. Validate the selected column before
// publishing a no-clobber copy, then pin that copy for the entire query.
export function shareTable(home, scope, attachment) {
  if (
    !scope?.name ||
    scope.original ||
    !keys(attachment, ["name", "base64"]) ||
    scope.name !== attachment.name ||
    !title.test(scope.name) ||
    !shareableName(scope.name) ||
    !usableColumn(scope.column) ||
    typeof attachment.base64 !== "string" ||
    attachment.base64.length > 4 * Math.ceil(limits.maxFileBytes / 3)
  )
    return { error: "请选择可共享的清单，核对文件名和统计条件。" }
  const decoded = decodeShare(attachment)
  if (decoded.error) return decoded
  try {
    const records = JSON.parse(decoded.text)
    if (
      !shareableName(scope.column) ||
      /(?:password|token|secret|api[_-]?key|密码|密钥|凭证|令牌|口令|私钥|身份[证号]|手机号码)/i.test(
        JSON.stringify(records),
      )
    )
      return { error: "清单可能含有敏感字段。请去掉这些字段再选择。" }
    project(records, scope.column)
  } catch {
    return { error: "请检查 JSON 数组和列名，每项都应有这一列的数值。没有保留副本。" }
  }
  try {
    return { ...scope, original: publishList(path.join(home, "work", "inbox"), scope.name, decoded.bytes) }
  } catch {
    return { error: "没有覆盖同名文件。请核对工作收件夹，或换一个文件名后再试。" }
  }
}

export function makeTable(home, scope) {
  let initial
  try {
    initial = columnData(home, scope, scope.original)
  } catch {
    return {
      error: scope.original
        ? "原清单已变化或无法读取。请指定文件名和完整条件重新查。"
        : "未读取完整数值列。请核对工作收件夹的文件名和列名，每行须有一个数值，最多三位小数。没有跳过缺项。",
    }
  }
  const { name, column } = scope
  const { hash, shape } = initial
  const refresh = () => columnData(home, scope, hash)
  let read = false
  return {
    kind: "table",
    name,
    hash,
    label: name + " · " + column + "统计",
    prompt: assignment(scope.tokens),
    read() {
      const latest = refresh()
      read = true
      return latest.shape
    },
    check(value) {
      if (!read) return null
      const plan = checkedPlan(value, scope, shape.rows)
      if (!plan) return null
      try {
        const fact = { kind: "table", name, hash, column, plan, ...evaluate(refresh(), plan) }
        return validTable(fact) ? fact : null
      } catch {
        return null
      }
    },
  }
}

export function validTable(f) {
  if (
    !keys(f, ["kind", "name", "hash", "column", "plan", "matched", "count", "sum", "sample"]) ||
    f.kind !== "table" ||
    typeof f.name !== "string" ||
    !title.test(f.name) ||
    typeof f.hash !== "string" ||
    !/^[0-9a-f]{64}$/.test(f.hash) ||
    !usableColumn(f.column) ||
    !validPlan(f.plan) ||
    !integer(f.matched) ||
    f.matched > f.plan.rows ||
    !integer(f.count) ||
    f.count !== (f.plan.take ? Math.min(f.plan.take, f.matched) : f.matched) ||
    !Number.isSafeInteger(f.sum) ||
    Math.abs(f.sum) > f.count * 1e12 ||
    !Array.isArray(f.sample) ||
    f.sample.length !== Math.min(5, f.count)
  )
    return false
  const seen = new Set()
  for (const r of f.sample) {
    if (
      !Array.isArray(r) ||
      r.length !== 3 ||
      !integer(r[0]) ||
      r[0] < 1 ||
      r[0] > f.plan.rows ||
      seen.has(r[0]) ||
      !amount(r[1]) ||
      (f.column === "数量" && r[1] < 0) ||
      !(r[2] === "" || (f.column === "数量" && displayName(r[2]))) ||
      !f.plan.where.every(([op, x]) => predicates[op](r[1], x))
    )
      return false
    seen.add(r[0])
  }
  const check = evaluate({ data: f.sample }, f.plan)
  if (JSON.stringify(check.sample) !== JSON.stringify(f.sample) || (f.count <= 5 && check.sum !== f.sum))
    return false
  return true
}
export function currentTable(home, f) {
  try {
    if (!validTable(f)) return false
    const source = columnData(home, f, f.hash)
    if (source.data.length !== f.plan.rows) return false
    const result = evaluate(source, f.plan)
    return Object.keys(result).every((k) => JSON.stringify(result[k]) === JSON.stringify(f[k]))
  } catch {
    return false
  }
}
function conditions(f) {
  const p = f.plan
  const where = p.where.map(([op, x]) => signs[op] + " " + x).join(" 且 ")
  const sort = p.order === "source" ? "原序" : p.order === "asc" ? "从小到大" : "从大到小"
  return (where || "全部") + "，" + sort + (p.take ? "取前 " + p.take + " 项" : "")
}
const line = ([i, n, label]) => "第 " + i + " 项" + (label ? " " + label : "") + "（" + n + "）"
function figures(f) {
  if (!f.count) return "共 " + f.plan.rows + " 项，没有符合条件的记录。"
  const avg = Math.round(f.sum / f.count) / 1000
  const mean = (f.sum % f.count ? "约 " : "") + avg
  return (
    "匹配 " +
    f.matched +
    " / " +
    f.plan.rows +
    " 项，" +
    (f.count !== f.matched ? "取 " + f.count + " 项，" : "") +
    "合计 " +
    f.sum / 1000 +
    "，平均 " +
    mean +
    "。"
  )
}
export function tableSummary(f) {
  return (
    "《" +
    f.name +
    "》" +
    f.column +
    " " +
    conditions(f) +
    "。" +
    figures(f) +
    (f.count ? "\n" + (f.count > 5 ? "前 5 项为" : "") + f.sample.map(line).join("、") + "。" : "")
  )
}
export function tableQuestion(q, f) {
  if (
    /^(?:那|这次|刚才|这些|这几项|它们)?(?:的)?(?:合计|总和|平均值?|均值|总数|一共|总共|有几项|多少项|数量)(?:是|有)?(?:多少|几项|几件)?(?:呢|来着)?$/.test(
      q,
    )
  )
    return "上次核对时，" + figures(f)
  if (
    /^(?:刚才|那|这个|这次)?(?:查的|用的)?(?:什么条件|筛选条件|来源|哪份清单|哪些项|是哪几项|具体有哪些|哪些|原始序号)(?:呢|是什么)?$/.test(
      q,
    )
  )
    return "上次核对的是" + tableSummary(f)
  const m =
    /^(?:那|刚才|结果里|其中)?第([0-9一二三四五六七八九十两]+)[项条个名](?:的)?(?:是哪个|是原来的第几项|原来是第几项|是什么|是多少|有多少|数量是多少|叫什么|呢)$/.exec(
      q,
    )
  if (!m) return null
  const i = parseNumber(m[1])
  if (!i || i > f.count) return "上次的统计结果没有这一项。"
  return f.sample[i - 1]
    ? "上次结果里第 " + i + " 项对应原清单" + line(f.sample[i - 1]) + "。"
    : "当时只保留了前五项，请指定清单和条件重新核对。"
}
