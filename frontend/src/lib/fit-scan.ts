/**
 * Minimal FIT reader used to triage a Garmin account export in the browser.
 *
 * It walks the record headers only far enough to read `file_id.type` and the
 * sport of `session` / `sport` messages, so the full decode (Garmin's FIT SDK)
 * stays on the server and only runs for real activities. Handles normal and
 * compressed-timestamp headers, both byte orders and developer fields.
 */

export const FIT_FILE_ACTIVITY = 4
export const FIT_SPORT_RUNNING = 1

const MESG_FILE_ID = 0
const MESG_SPORT = 12
const MESG_SESSION = 18

export interface FitSummary {
  fileType: number | null
  /** Sports of the session messages (or the sport message as fallback). */
  sports: number[]
}

interface Definition {
  global: number
  little: boolean
  fields: { num: number; offset: number; size: number }[]
  size: number
}

export function isFit(bytes: Uint8Array): boolean {
  return (
    bytes.length >= 12 &&
    bytes[8] === 0x2e && // "."
    bytes[9] === 0x46 && // "F"
    bytes[10] === 0x49 && // "I"
    bytes[11] === 0x54 // "T"
  )
}

export function scanFit(bytes: Uint8Array): FitSummary | null {
  if (!isFit(bytes)) return null
  const headerSize = bytes[0]
  if (headerSize !== 12 && headerSize !== 14) return null
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  const dataSize = view.getUint32(4, true)
  const end = Math.min(headerSize + dataSize, bytes.length)

  const defs: (Definition | undefined)[] = new Array(16)
  const summary: FitSummary = { fileType: null, sports: [] }
  const sessionSports: number[] = []
  let sportMesg: number | null = null
  let pos = headerSize

  const read = (def: Definition, at: number, num: number): number | null => {
    const f = def.fields.find((x) => x.num === num)
    if (!f || f.size < 1 || at + f.offset >= end) return null
    const value = bytes[at + f.offset] // enum/uint8 fields
    return value === 0xff ? null : value
  }

  const onData = (def: Definition, at: number) => {
    if (def.global === MESG_FILE_ID) summary.fileType = read(def, at, 0)
    else if (def.global === MESG_SESSION) {
      const sport = read(def, at, 5)
      if (sport !== null) sessionSports.push(sport)
    } else if (def.global === MESG_SPORT) sportMesg = read(def, at, 0)
  }

  while (pos < end) {
    const header = bytes[pos++]
    if (header & 0x80) {
      // Compressed timestamp header: local type in bits 5-6
      const def = defs[(header >> 5) & 0x03]
      if (!def) break
      onData(def, pos)
      pos += def.size
      continue
    }
    const local = header & 0x0f
    if (header & 0x40) {
      // Definition message
      if (pos + 5 > end) break
      const little = bytes[pos + 1] === 0
      const global = little
        ? bytes[pos + 2] | (bytes[pos + 3] << 8)
        : (bytes[pos + 2] << 8) | bytes[pos + 3]
      const count = bytes[pos + 4]
      pos += 5
      const fields: Definition["fields"] = []
      let size = 0
      for (let i = 0; i < count && pos + 3 <= end; i++, pos += 3) {
        fields.push({ num: bytes[pos], offset: size, size: bytes[pos + 1] })
        size += bytes[pos + 1]
      }
      if (header & 0x20) {
        // Developer field definitions: only their sizes matter here
        const devCount = bytes[pos++]
        for (let i = 0; i < devCount && pos + 3 <= end; i++, pos += 3) {
          size += bytes[pos + 1]
        }
      }
      defs[local] = { global, little, fields, size }
    } else {
      const def = defs[local]
      if (!def) break
      onData(def, pos)
      pos += def.size
    }
  }
  summary.sports = sessionSports.length
    ? sessionSports
    : sportMesg !== null
      ? [sportMesg]
      : []
  return summary
}

/** True when the file may hold a run: an activity whose sport is running
 * (or unknown, in which case the server decides). */
export function mayBeRun(summary: FitSummary | null): boolean {
  if (!summary || summary.fileType !== FIT_FILE_ACTIVITY) return false
  return (
    summary.sports.length === 0 || summary.sports.includes(FIT_SPORT_RUNNING)
  )
}
