// Presentation only. Neither this marker nor a missing one can make an
// ineligible receipt visible. Keep both sides' text out of the marker.
import fs from "node:fs"
import path from "node:path"
import {randomUUID} from "node:crypto"
import {digest} from "./work-source.js"

function folder(home) {
  const dir = path.join(fs.realpathSync(home), "chat-ui")
  const st = fs.lstatSync(dir, {throwIfNoEntry:false})
  if (!st) return null
  if (!st.isDirectory() || fs.realpathSync(dir) !== dir) throw Error("invalid display folder")
  return dir
}

function write(home, session, job) {
  const dir = folder(home)
  if (!dir) return
  const stat = fs.lstatSync(path.join(dir, session + ".jsonl"), {throwIfNoEntry:false})
  if (!stat) return
  if (!stat.isFile() || stat.nlink !== 1) throw Error("invalid display file")
  // The host doesn't need to read, copy or hash any conversation text.
  const pos = [job, digest(session), stat.size]
  const file = path.join(dir,"work-position.json")
  const tmp = file+"."+randomUUID()
  const fd = fs.openSync(tmp,"wx",0o600)
  try {
    try {
      fs.writeFileSync(fd, JSON.stringify({pos,check:digest(JSON.stringify(pos))}))
      fs.fsyncSync(fd)
    } finally {
      fs.closeSync(fd)
    }
    fs.renameSync(tmp,file)
  } catch(e) {
    try {fs.unlinkSync(tmp)} catch {}
    throw e
  }
}

export function verifiedOffsets(rows, ends) {
  return Array.isArray(ends) && rows.length === ends.length &&
    ends.every((v,i) => Number.isSafeInteger(v) && v > (ends[i-1] ?? 0))
}

function read(home, session, job, rows, ends) {
  const dir=folder(home)
  if (!dir) return {}
  const file=path.join(dir,"work-position.json")
  const stat=fs.lstatSync(file,{throwIfNoEntry:false})
  if (!stat) return {}
  if (!stat.isFile() || stat.nlink!==1 || stat.size>512) throw Error("invalid position")
  const {pos,check}=JSON.parse(fs.readFileSync(file,"utf8"))
  if (!Array.isArray(pos) || pos.length!==3 || !pos.slice(0,2).every(v=>typeof v==="string" && /^[a-f0-9]{64}$/.test(v))
      || !Number.isSafeInteger(pos[2]) || pos[2]<0 || digest(JSON.stringify(pos))!==check) throw Error("invalid marker")
  // A previous job may have been replaced since this view was recorded.
  if (pos[0]!==job) return {}
  if (pos[1]!==digest(session)) return {hidden:true}
  if (!verifiedOffsets(rows, ends)) return {}
  const row=rows[ends.indexOf(pos[2])]
  return row ? {afterId:row.id} : {}
}

export function workPosition(log) {
  let room, anchor, shown
  return {
    bind(home,session,job,rows,ends,retained) {
      room=typeof session==="string" && /^chat-[a-zA-Z0-9_-]{1,59}$/.test(session) && !session.endsWith("-work") ? session : null
      anchor={}
      if (!room || !job) return
      if (shown?.job===job && retained.some(r=>r.id===shown.id)) {
        anchor={hidden:true}
        return
      }
      try { anchor=read(home,room,job,rows,ends) }
      catch {
        log("[degraded] work position could not be verified")
        anchor={hidden:true}
      }
    },
    confirmed(home,job,id) {
      if (!room || !job) return
      shown={job,id}
      try { write(home,room,job) }
      catch {log("[degraded] work position could not be saved")}
    },
    place(previous) {
      if (!previous || previous.choices) return previous
      if (anchor?.hidden) return null
      return anchor?.afterId ? {...previous, afterId:anchor.afterId} : previous
    },
  }
}
