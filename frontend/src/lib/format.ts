/** Formatting helpers. All inputs are SI units (m, s, m/s). */

export const TZ = Intl.DateTimeFormat().resolvedOptions().timeZone

export function paceSeconds(speed?: number | null): number | null {
  if (!speed || speed <= 0.05) return null
  return 1000 / speed
}

export function fmtPaceSec(sec?: number | null): string {
  if (sec == null || !Number.isFinite(sec) || sec <= 0) return "--:--"
  const total = Math.round(sec)
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}:${s.toString().padStart(2, "0")}`
}

export function fmtPace(speed?: number | null, unit = true): string {
  const s = fmtPaceSec(paceSeconds(speed))
  return unit && s !== "--:--" ? `${s} /km` : s
}

export function fmtDuration(seconds?: number | null): string {
  if (seconds == null || !Number.isFinite(seconds)) return "--"
  const total = Math.round(Math.abs(seconds))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const sign = seconds < 0 ? "-" : ""
  if (h > 0)
    return `${sign}${h}:${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`
  return `${sign}${m}:${s.toString().padStart(2, "0")}`
}

export function fmtHours(seconds?: number | null): string {
  if (!seconds) return "0h"
  const h = Math.floor(seconds / 3600)
  const m = Math.round((seconds % 3600) / 60)
  if (h === 0) return `${m}m`
  return `${h}h ${m.toString().padStart(2, "0")}m`
}

export function fmtKm(meters?: number | null, digits = 2): string {
  if (meters == null || !Number.isFinite(meters)) return "--"
  return (meters / 1000).toFixed(digits)
}

export function fmtNum(
  value?: number | null,
  digits = 0,
  fallback = "--",
): string {
  if (value == null || !Number.isFinite(value)) return fallback
  return value.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

export function fmtSigned(value?: number | null, digits = 0): string {
  if (value == null || !Number.isFinite(value)) return "--"
  const s = fmtNum(Math.abs(value), digits)
  return value > 0 ? `+${s}` : value < 0 ? `−${s}` : s
}

const dateFmt = new Intl.DateTimeFormat(undefined, {
  day: "numeric",
  month: "short",
  year: "numeric",
})
const dateTimeFmt = new Intl.DateTimeFormat(undefined, {
  weekday: "short",
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
})
const shortDateFmt = new Intl.DateTimeFormat(undefined, {
  day: "numeric",
  month: "short",
})

/** Date-only strings ("2026-03-01") are local days, not UTC midnight. */
function toDate(value: string | Date): Date {
  if (typeof value !== "string") return value
  return new Date(value.length === 10 ? `${value}T00:00:00` : value)
}

export function fmtDate(value?: string | Date | null): string {
  if (!value) return "--"
  return dateFmt.format(toDate(value))
}

export function fmtDateTime(value?: string | Date | null): string {
  if (!value) return "--"
  return dateTimeFmt.format(typeof value === "string" ? new Date(value) : value)
}

export function fmtShortDate(value?: string | Date | null): string {
  if (!value) return "--"
  return shortDateFmt.format(toDate(value))
}

/** "4:35" or "4.35" -> seconds per km. */
export function parsePace(text: string): number | null {
  const t = text.trim()
  if (!t) return null
  const m = t.match(/^(\d{1,2})[:.,'](\d{1,2})$/)
  if (m) return Number(m[1]) * 60 + Number(m[2])
  const n = Number(t)
  return Number.isFinite(n) && n > 0 ? n * 60 : null
}

/** "1:23:45" | "23:45" | "45" -> seconds. */
export function parseDuration(text: string): number | null {
  const parts = text.trim().split(":").map(Number)
  if (!parts.length || parts.some((p) => !Number.isFinite(p) || p < 0))
    return null
  return parts.reduce((acc, p) => acc * 60 + p, 0) || null
}

export const WORKOUT_TYPES = [
  "recovery",
  "easy",
  "long",
  "tempo",
  "intervals",
  "race",
] as const

export type WorkoutTypeKey = (typeof WORKOUT_TYPES)[number]

export const WORKOUT_LABELS: Record<string, string> = {
  recovery: "Recovery",
  easy: "Easy",
  long: "Long run",
  tempo: "Tempo",
  intervals: "Intervals",
  race: "Race",
}

export const EFFORT_LABELS: Record<string, string> = {
  "400": "400 m",
  "800": "800 m",
  "1000": "1 km",
  "1609.344": "1 mile",
  "3000": "3 km",
  "5000": "5 km",
  "10000": "10 km",
  "15000": "15 km",
  "21097.5": "Half marathon",
  "30000": "30 km",
  "42195": "Marathon",
}

export function zoneRange(
  low: number | null,
  high: number | null,
  fmt: (v: number) => string,
  unit = "",
): string {
  const u = unit ? ` ${unit}` : ""
  if (low == null && high == null) return "--"
  if (low == null) return `< ${fmt(high as number)}${u}`
  if (high == null) return `> ${fmt(low)}${u}`
  return `${fmt(low)}–${fmt(high)}${u}`
}

/** Pace bands come as speeds (m/s); show them as slower–faster pace. */
export function paceBand(low: number | null, high: number | null): string {
  const p = (v: number) => fmtPaceSec(1000 / v)
  if (low == null && high == null) return "--"
  if (low == null) return `> ${p(high as number)} /km`
  if (high == null) return `< ${p(low)} /km`
  return `${p(low)}–${p(high)} /km`
}

/** Local calendar date as YYYY-MM-DD. */
export function isoDate(d: Date): string {
  const m = (d.getMonth() + 1).toString().padStart(2, "0")
  const day = d.getDate().toString().padStart(2, "0")
  return `${d.getFullYear()}-${m}-${day}`
}

export function daysAgo(n: number): Date {
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - n)
  return d
}

const monthFmt = new Intl.DateTimeFormat(undefined, {
  month: "short",
  year: "2-digit",
})
export function fmtMonth(value: string): string {
  return monthFmt.format(new Date(`${value}T00:00:00`))
}
