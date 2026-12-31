// Installed in the computer preset itself, including when a session is resumed.
// Only the host can bind a single live Agent to a fixed, one-shot program.
export const inject = ["tools"]
const grants = new Map()
const blocked = "这次电脑操作没有对应的一次性确认。"

export function grantComputer(agent, {id, program, steps, valid, onSelect}) {
  if (!agent || grants.has(agent)) throw Error(blocked)
  let index = -1
  const check = exec => {
    if (exec.host !== undefined || exec.rootCallId !== id || !valid()) return blocked
    if (index === -1) {
      if (exec.name !== "cua_run_code" || exec.callId !== id ||
          !matches(exec.arguments,program)) return blocked
    } else {
      const step = steps[index]
      if (!step || exec.name !== "cua" || !matches(exec.arguments, step)) return blocked
      if (step.method === "getApp") onSelect()
    }
    index++
  }
  grants.set(agent,check)
  return { count:()=>index, close:()=>grants.delete(agent) }
}

function matches(actual, expected) {
  if (actual === expected) return true
  if (!actual || !expected || typeof actual !== "object" || typeof expected !== "object" ||
      Array.isArray(actual) || Object.keys(actual).length !== Object.keys(expected).length) return false
  return Object.keys(expected).every(key=>Object.hasOwn(actual,key) && matches(actual[key],expected[key]))
}

export function apply(ctx) {
  ctx.effect(()=>ctx.tools.guard(exec=>{
    const check = grants.get(exec.agent)
    return check ? check(exec) : blocked
  }))
}
