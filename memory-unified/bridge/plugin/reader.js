// DSH preset plugin. The native registry exposes this single tool instead of a filesystem or shell.
// A capability is bound to a live child, never to a caller-supplied filename or session id.
export const inject = ["tools"]
const grants = new Map()

export function grantRead(childId, lookup, valid = () => true) {
  if (!childId || grants.has(childId)) throw Error("cannot bind reader")
  const grant = { lookup, valid, started: false, read: false }
  grants.set(childId, grant)
  return {
    get used() {
      return grant.read
    },
    close() {
      if (grants.get(childId) === grant) grants.delete(childId)
    },
  }
}

export function apply(ctx) {
  ctx.tools.register({
    name: "yunxi_read_record",
    description:
      "只读查询此任务授权的一条清单记录、单列数值的行数与精度、一段匿名忙闲时间或一份文档的命中行号。没有文件路径或其他参数。",
    parameters: { type: "object", properties: {}, required: [], additionalProperties: false },
    output: { schema: { type: "string" }, render: (_, value) => [{ type: "text", text: value }] },
    async execute(args, exec) {
      const grant = grants.get(exec.agent?.id)
      if (!grant || grant.started || !grant.valid() || !args || Array.isArray(args) || typeof args !== "object" || Object.keys(args).length)
        throw Error("本次任务没有对应的读取授权。")
      exec.signal.throwIfAborted()
      // Reserve before awaiting so two calls cannot share one permission.
      grant.started = true
      const row = await grant.lookup.read(exec.signal)
      exec.signal.throwIfAborted()
      if (grants.get(exec.agent?.id) !== grant || !grant.valid()) throw Error("本次任务已停止。")
      grant.read = true
      return JSON.stringify(
        ["agenda", "document", "table"].includes(grant.lookup.kind) ? row : { position: grant.lookup.ordinal, ...row },
      )
    },
  })
}

export function registerReader(ctx) {
  return ctx.agentPresets.register({
    id: "yunxi-readonly",
    name: "云熙 · 已授权记录",
    order: 99,
    plugins: [
      {
        id: "persona",
        name: "@deepseek-ai/dsh-persona",
        config: {
          prefix: "核对用户已授权的工作记录。只根据当前工具返回的事实作答。",
          complete: true,
          includeRuntimeContext: false,
        },
      },
      {
        id: "tool-registry-native",
        name: "@deepseek-ai/dsh-tool-registry-native",
        config: { allow: ["yunxi_read_record"] },
      },
      { id: "record-reader", name: "@local/dsh-yunxi/reader" },
    ],
  })
}
