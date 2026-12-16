import type { ActivityStreams } from "@/client"

export type Num = number | null

/** Centered moving average over ``window`` samples, ignoring nulls. */
export function smooth(values: Num[], window: number): Num[] {
  if (window <= 1) return values
  const n = values.length
  const half = Math.floor(window / 2)
  const sums = new Float64Array(n + 1)
  const counts = new Float64Array(n + 1)
  for (let i = 0; i < n; i++) {
    const v = values[i]
    sums[i + 1] = sums[i] + (v == null ? 0 : v)
    counts[i + 1] = counts[i] + (v == null ? 0 : 1)
  }
  const out: Num[] = new Array(n)
  for (let i = 0; i < n; i++) {
    if (values[i] == null) {
      out[i] = null
      continue
    }
    const a = Math.max(0, i - half)
    const b = Math.min(n, i + half + 1)
    const c = counts[b] - counts[a]
    out[i] = c > 0 ? (sums[b] - sums[a]) / c : null
  }
  return out
}

/** Index of the sample whose x is closest to ``x`` (xs ascending). */
export function nearestIndex(xs: ArrayLike<number>, x: number): number {
  let lo = 0
  let hi = xs.length - 1
  if (hi < 0) return 0
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (xs[mid] < x) lo = mid + 1
    else hi = mid
  }
  if (lo > 0 && Math.abs(xs[lo - 1] - x) < Math.abs(xs[lo] - x)) return lo - 1
  return lo
}

export function interpAt(
  xs: ArrayLike<number>,
  ys: ArrayLike<number>,
  x: number,
): number {
  const n = xs.length
  if (n === 0) return Number.NaN
  if (x <= xs[0]) return ys[0]
  if (x >= xs[n - 1]) return ys[n - 1]
  let lo = 0
  let hi = n - 1
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1
    if (xs[mid] <= x) lo = mid
    else hi = mid
  }
  const span = xs[hi] - xs[lo]
  if (span <= 0) return ys[lo]
  return ys[lo] + ((ys[hi] - ys[lo]) * (x - xs[lo])) / span
}

/** Robust axis range: percentiles with padding (ignores spikes). */
export function robustRange(
  values: Num[],
  lo = 0.01,
  hi = 0.99,
  pad = 0.08,
): [number, number] | null {
  const v = values.filter((x): x is number => x != null && Number.isFinite(x))
  if (v.length === 0) return null
  v.sort((a, b) => a - b)
  const a = v[Math.floor(lo * (v.length - 1))]
  const b = v[Math.ceil(hi * (v.length - 1))]
  const span = Math.max(b - a, Math.abs(b) * 0.02, 1e-6)
  return [a - span * pad, b + span * pad]
}

export interface RangeStats {
  distance_m: number
  elapsed_s: number
  moving_s: number
  avg_speed: number | null
  avg_gap: number | null
  avg_hr: number | null
  max_hr: number | null
  avg_power: number | null
  max_power: number | null
  avg_cadence: number | null
  avg_stride: number | null
  elevation_gain: number
  elevation_loss: number
  avg_grade: number | null
  efficiency: number | null
}

/** Sector analysis between sample indices [i0, i1] (inclusive). */
export function rangeStats(
  s: ActivityStreams,
  i0: number,
  i1: number,
): RangeStats {
  const a = Math.max(0, Math.min(i0, i1))
  const b = Math.min(s.time_s.length - 1, Math.max(i0, i1))
  let moving = 0
  const acc = {
    gap: [0, 0],
    hr: [0, 0],
    power: [0, 0],
    cad: [0, 0],
    stride: [0, 0],
  }
  let maxHr: number | null = null
  let maxPower: number | null = null
  let gain = 0
  let loss = 0
  for (let i = a + 1; i <= b; i++) {
    const dt = Math.min(s.time_s[i] - s.time_s[i - 1], 10)
    if (!s.moving[i]) continue
    moving += dt
    const add = (key: keyof typeof acc, v: Num | undefined) => {
      if (v == null) return
      acc[key][0] += v * dt
      acc[key][1] += dt
    }
    add("gap", s.gap_speed_mps?.[i])
    add("hr", s.heart_rate?.[i])
    add("power", s.power_w?.[i])
    const c = s.cadence_spm?.[i]
    if (c != null && c >= 60) add("cad", c)
    add("stride", s.stride_m?.[i])
    const hr = s.heart_rate?.[i]
    if (hr != null) maxHr = maxHr == null ? hr : Math.max(maxHr, hr)
    const p = s.power_w?.[i]
    if (p != null) maxPower = maxPower == null ? p : Math.max(maxPower, p)
  }
  const alt = s.altitude_m
  if (alt) {
    let ref: number | null = null
    for (let i = a; i <= b; i++) {
      const v = alt[i]
      if (v == null) continue
      if (ref == null) {
        ref = v
        continue
      }
      const d = v - ref
      if (d >= 1) {
        gain += d
        ref = v
      } else if (d <= -1) {
        loss -= d
        ref = v
      }
    }
  }
  const mean = (key: keyof typeof acc) =>
    acc[key][1] > 0 ? acc[key][0] / acc[key][1] : null
  const distance = s.distance_m[b] - s.distance_m[a]
  const avgGap = mean("gap")
  const avgHr = mean("hr")
  let avgGrade: number | null = null
  if (alt && distance > 20) {
    const a0 = alt[a]
    const a1 = alt[b]
    if (a0 != null && a1 != null) avgGrade = ((a1 - a0) / distance) * 100
  }
  return {
    distance_m: distance,
    elapsed_s: s.time_s[b] - s.time_s[a],
    moving_s: moving,
    avg_speed: moving > 0 ? distance / moving : null,
    avg_gap: avgGap,
    avg_hr: avgHr,
    max_hr: maxHr,
    avg_power: mean("power"),
    max_power: maxPower,
    avg_cadence: mean("cad"),
    avg_stride: mean("stride"),
    elevation_gain: gain,
    elevation_loss: loss,
    avg_grade: avgGrade,
    efficiency: avgGap && avgHr ? (avgGap * 60) / avgHr : null,
  }
}

/**
 * Time delta of B relative to A at equal distance (positive = B behind),
 * sampled every ``step`` meters.
 */
export function timeDelta(
  a: ActivityStreams,
  b: ActivityStreams,
  step = 10,
): { distance: number[]; delta: number[] } {
  const maxD = Math.min(
    a.distance_m[a.distance_m.length - 1] ?? 0,
    b.distance_m[b.distance_m.length - 1] ?? 0,
  )
  const distance: number[] = []
  const delta: number[] = []
  const ta = activeTime(a)
  const tb = activeTime(b)
  const da = strictlyIncreasing(a.distance_m)
  const db = strictlyIncreasing(b.distance_m)
  for (let d = 0; d <= maxD; d += step) {
    distance.push(d)
    delta.push(interpAt(db, tb, d) - interpAt(da, ta, d))
  }
  return { distance, delta }
}

/** Elapsed time with long pauses compressed (matches backend logic). */
export function activeTime(s: ActivityStreams): number[] {
  const out = new Array<number>(s.time_s.length)
  let acc = 0
  for (let i = 0; i < s.time_s.length; i++) {
    if (i > 0) {
      const dt = s.time_s[i] - s.time_s[i - 1]
      acc += dt > 10 ? 1 : dt
    }
    out[i] = acc
  }
  return out
}

function strictlyIncreasing(values: number[]): number[] {
  return values.map((v, i) => v + i * 1e-6)
}

export function paceFromSpeed(
  values: Num[] | null | undefined,
  minSpeed = 1.0,
): Num[] {
  if (!values) return []
  return values.map((v) => (v == null || v < minSpeed ? null : 1000 / v))
}
