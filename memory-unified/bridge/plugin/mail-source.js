const MAX_BYTES = 256 * 1024
const MAX_HEADER_BYTES = 32 * 1024
const MAX_HEADERS = 128
const MAX_PARTS = 64
const MAX_DEPTH = 6
const utf8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true })
const unsafeText = /[\x00-\x08\x0B-\x1F\x7F-\x9F\u061C\u200B\u200E\u200F\u2028-\u202E\u2060\u2066-\u2069\uFEFF\uFFFD\p{Cs}]/u
const mimeToken = "[!#$%&'*+.^_\u0060|~0-9A-Za-z-]+"
const mediaType = new RegExp('^' + mimeToken + '/' + mimeToken)
const dispositionType = new RegExp('^' + mimeToken)
const mimeParameter = new RegExp('^[ \\t]*;[ \\t]*(' + mimeToken + ')[ \\t]*=[ \\t]*("(?:(?:[^"\\\\]|\\\\[ -~]))*"|' + mimeToken + ')')
const dotAtomAddress = /^[A-Za-z0-9!#$%&'*+/=?^_\u0060{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_\u0060{|}~-]+)*@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$/

function invalidMail() {
  throw new Error('Unsupported, malformed or ambiguous EML message')
}

function trimWsp(text) {
  let start = 0, end = text.length
  while (start < end && (text[start] === ' ' || text[start] === '\t')) start++
  while (end > start && (text[end-1] === ' ' || text[end-1] === '\t')) end--
  return text.slice(start, end)
}

function normalizeText(text) {
  const normalized = text.replaceAll('\r\n', '\n')
  if (unsafeText.test(normalized)) invalidMail()
  return normalized
}

function splitEntity(input) {
  const separator = input.indexOf('\n\n')
  if (input.startsWith('\n')) return { headers: new Map(), content: input.slice(1) }
  if (separator < 0 || Buffer.byteLength(input.slice(0, separator)) > MAX_HEADER_BYTES) invalidMail()

  const headers = new Map()
  let values
  for (const [index, line] of input.slice(0, separator).split('\n').entries()) {
    if (index >= MAX_HEADERS) invalidMail()
    if (/^[ \t]/.test(line)) {
      if (!values) invalidMail()
      values[values.length - 1] += ' ' + trimWsp(line)
      continue
    }
    const match = /^([!-9;-~]+):[ \t]*(.*)$/.exec(line)
    if (!match) invalidMail()
    const name = match[1].toLowerCase()
    values = headers.get(name) ?? []
    values.push(trimWsp(match[2]))
    headers.set(name, values)
  }
  return { headers, content: input.slice(separator + 2) }
}

function singleHeader(headers, name) {
  const values = headers.get(name)
  if (values && values.length !== 1) invalidMail()
  return values?.[0]
}

function fromBytes(bytes, charset) {
  switch (charset.toLowerCase()) {
    case 'ascii':
    case 'us-ascii':
      if (bytes.some(byte => byte > 127)) invalidMail()
      return bytes.toString('ascii')
    case 'utf-8':
    case 'utf8':
      try {
        return utf8.decode(bytes)
      } catch {
        invalidMail()
      }
      break
    default:
      invalidMail()
  }
}

function base64Bytes(text) {
  // Buffer accepts omitted padding, nonzero pad bits and unrelated characters.
  const bytes = Buffer.from(text, 'base64')
  if (bytes.toString('base64') !== text) invalidMail()
  return bytes
}

function quotedPrintableBytes(text, inHeader) {
  const bytes = []
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i)
    if (code === 61) {
      if (!inHeader && text[i + 1] === '\n') {
        i++
        continue
      }
      const hex = text.slice(i + 1, i + 3)
      if (!/^[0-9a-fA-F]{2}$/.test(hex)) invalidMail()
      bytes.push(Number.parseInt(hex, 16))
      i += 2
    } else if (inHeader && text[i] === '_') {
      bytes.push(32)
    } else {
      if (code > 126 || (code < 32 && (inHeader || (code !== 9 && code !== 10)))) invalidMail()
      bytes.push(code)
    }
  }
  return Buffer.from(bytes)
}

function displayHeader(value) {
  const fragments = value.split(/([ \t]+)/)
  let output = ''
  let whitespace = ''
  let previousEncoded = false
  for (const fragment of fragments) {
    if (/^[ \t]+$/.test(fragment)) {
      whitespace = fragment
      continue
    }
    const encoded = /^=\?([^? \t]+)\?([bq])\?([^? \t]+)\?=$/i.exec(fragment)
    if (encoded) {
      if (fragment.length > 75) invalidMail()
      const [, charset, transfer, payload] = encoded
      const bytes = transfer.toLowerCase() === 'b' ? base64Bytes(payload) : quotedPrintableBytes(payload, true)
      if (!previousEncoded) output += whitespace
      output += fromBytes(bytes, charset)
    } else {
      if (fragment.includes('=?')) invalidMail()
      output += whitespace + fragment
    }
    whitespace = ''
    previousEncoded = Boolean(encoded)
  }
  if (/[\r\n]/.test(output) || unsafeText.test(output)) invalidMail()
  return output.replaceAll('\t', ' ').trim()
}

function sender(value) {
  if (dotAtomAddress.test(value)) return value
  const named = /^([^<>]*)<([^<>]+)>$/.exec(value)
  if (!named || !dotAtomAddress.test(named[2])) invalidMail()
  const [, rawName, address] = named
  if (!rawName?.trim()) return address

  const name = rawName.trim()
  if (name.startsWith('"') && name.endsWith('"')) {
    const quoted = name.slice(1, -1)
    if (/["\\<>]/.test(quoted) || !quoted.trim()) invalidMail()
    return '"' + quoted.replaceAll('\t', ' ') + '" <' + address + '>'
  }
  const decoded = displayHeader(name)
  if (!decoded || /[<>,:;@"\\()[\]]/.test(decoded)) invalidMail()
  return decoded + ' <' + address + '>'
}

function parseMimeValue(input, type) {
  const prefix = type.exec(input)?.[0]
  if (!prefix) invalidMail()
  const parameters = new Map()
  let rest = trimWsp(input.slice(prefix.length))
  while (rest) {
    const match = mimeParameter.exec(rest)
    if (!match) invalidMail()
    const name = match[1].toLowerCase()
    if (parameters.has(name)) invalidMail()
    const value = match[2].startsWith('"')
      ? match[2].slice(1, -1).replace(/\\([ -~])/g, '$1')
      : match[2]
    parameters.set(name, value)
    rest = trimWsp(rest.slice(match[0].length))
  }
  return { type: prefix.toLowerCase(), parameters }
}

function multipartEntities(content, boundary) {
  if (!boundary || !/^[0-9A-Za-z'()+_,./:=? -]{1,70}$/.test(boundary) || boundary.endsWith(' ')) invalidMail()
  const opening = '--' + boundary
  const closing = opening + '--'
  const parts = []
  let part = null
  for (const line of content.split('\n')) {
    if (!line.startsWith(opening)) {
      if (part) part.push(line)
      continue
    }
    const marker = trimWsp(line)
    if (marker === opening || marker === closing) {
      if (part) parts.push(part.join('\n'))
      if (parts.length > MAX_PARTS) invalidMail()
      if (marker === closing) {
        if (!parts.length) invalidMail()
        return parts
      }
      part = []
    } else if (part) {
      part.push(line)
    }
  }
  invalidMail()
}

function plainText(content, transfer, charset) {
  if (transfer === '7bit' && /[^\x00-\x7F]/.test(content)) invalidMail()
  let bytes
  switch (transfer) {
    case '7bit':
    case '':
    case '8bit':
      bytes = Buffer.from(content, 'utf8')
      break
    case 'base64':
      bytes = base64Bytes(content.replace(/[ \t\n]/g, ''))
      break
    case 'quoted-printable':
      bytes = quotedPrintableBytes(content, false)
      break
    default:
      invalidMail()
  }
  return normalizeText(fromBytes(bytes, charset))
}

function selectPlainText(entity, state, depth) {
  if (++state.parts > MAX_PARTS || depth > MAX_DEPTH) invalidMail()
  const { headers, content } = entity
  const media = parseMimeValue(singleHeader(headers, 'content-type') ?? 'text/plain', mediaType)
  const disposition = parseMimeValue(singleHeader(headers, 'content-disposition') ?? 'inline', dispositionType)
  const transfer = singleHeader(headers, 'content-transfer-encoding')
  const encoding = transfer?.toLowerCase() ?? ''
  if (transfer === '') invalidMail()

  const names = [...media.parameters.keys(), ...disposition.parameters.keys()]
  if (disposition.type !== 'inline' || names.some(name => /^(?:file)?name(?:\*|$)/.test(name))) return
  if (names.some(name => /^(?:boundary|charset)\*/.test(name))) invalidMail()

  if (media.type === 'multipart/mixed' || media.type === 'multipart/alternative') {
    if (encoding && encoding !== '7bit' && encoding !== '8bit') invalidMail()
    if (encoding === '7bit' && /[^\x00-\x7F]/.test(content)) invalidMail()
    for (const part of multipartEntities(content, media.parameters.get('boundary'))) {
      selectPlainText(splitEntity(part), state, depth + 1)
    }
  } else if (media.type === 'text/plain') {
    if (state.body !== undefined) invalidMail()
    state.body = plainText(content, encoding, media.parameters.get('charset') ?? 'utf-8')
  } else if (media.type.startsWith('multipart/')) {
    invalidMail()
  }
}

/** Extract one local plain-text message from a decoded UTF-8 EML string. */
export function parseMail(raw) {
  if (typeof raw !== 'string' || Buffer.byteLength(raw) > MAX_BYTES) invalidMail()
  const entity = splitEntity(normalizeText(raw))
  const fromValue = singleHeader(entity.headers, 'from')
  const subject = displayHeader(singleHeader(entity.headers, 'subject') ?? '')
  const date = (singleHeader(entity.headers, 'date') ?? '').replaceAll('\t', ' ')
  if (!fromValue || !subject) invalidMail()
  const from = sender(fromValue)
  const state = { parts: 0, body: undefined }
  selectPlainText(entity, state, 0)
  if (!state.body?.trim()) invalidMail()
  return { from, subject, date, body: state.body }
}
