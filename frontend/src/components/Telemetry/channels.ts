import type { ActivityStreams } from "@/client"
import type { MetricKey } from "@/components/charts/palette"
import { fmtNum, fmtPaceSec } from "@/lib/format"
import { type Num, paceFromSpeed, smooth } from "@/lib/telemetry"

export interface ChannelDef {
  key: MetricKey
  label: string
  unit: string
  height: number
  inverse?: boolean
  area?: boolean
  /** Higher values read as "more" (used for map colouring legends). */
  lowLabel: string
  highLabel: string
  compute: (s: ActivityStreams, window: number) => Num[] | null
  format: (v: number) => string
  axisFormat?: (v: number) => string
}

const cadence = (s: ActivityStreams): Num[] | null =>
  s.cadence_spm
    ? s.cadence_spm.map((v) => (v == null || v < 60 ? null : v))
    : null

export const CHANNELS: ChannelDef[] = [
  {
    key: "pace",
    label: "Pace",
    unit: "/km",
    height: 120,
    inverse: true,
    lowLabel: "Slower",
    highLabel: "Faster",
    compute: (s, w) => paceFromSpeed(smooth(s.speed_mps ?? [], w)),
    format: (v) => fmtPaceSec(v),
    axisFormat: (v) => fmtPaceSec(v),
  },
  {
    key: "gap",
    label: "GAP",
    unit: "/km",
    height: 120,
    inverse: true,
    lowLabel: "Slower",
    highLabel: "Faster",
    compute: (s, w) => paceFromSpeed(smooth(s.gap_speed_mps ?? [], w)),
    format: (v) => fmtPaceSec(v),
    axisFormat: (v) => fmtPaceSec(v),
  },
  {
    key: "hr",
    label: "Heart rate",
    unit: "bpm",
    height: 100,
    lowLabel: "Lower",
    highLabel: "Higher",
    compute: (s, w) => (s.heart_rate ? smooth(s.heart_rate, w) : null),
    format: (v) => fmtNum(v),
  },
  {
    key: "power",
    label: "Power",
    unit: "W",
    height: 100,
    lowLabel: "Lower",
    highLabel: "Higher",
    compute: (s, w) => (s.power_w ? smooth(s.power_w, w) : null),
    format: (v) => fmtNum(v),
  },
  {
    key: "cadence",
    label: "Cadence",
    unit: "spm",
    height: 84,
    lowLabel: "Lower",
    highLabel: "Higher",
    compute: (s, w) => {
      const c = cadence(s)
      return c ? smooth(c, w) : null
    },
    format: (v) => fmtNum(v),
  },
  {
    key: "stride",
    label: "Stride length",
    unit: "m",
    height: 84,
    lowLabel: "Shorter",
    highLabel: "Longer",
    compute: (s, w) => (s.stride_m ? smooth(s.stride_m, w) : null),
    format: (v) => fmtNum(v, 2),
    axisFormat: (v) => v.toFixed(2),
  },
  {
    key: "elevation",
    label: "Elevation",
    unit: "m",
    height: 84,
    area: true,
    lowLabel: "Lower",
    highLabel: "Higher",
    compute: (s) => s.altitude_m ?? null,
    format: (v) => fmtNum(v, 1),
  },
  {
    key: "grade",
    label: "Grade",
    unit: "%",
    height: 72,
    area: true,
    lowLabel: "Downhill",
    highLabel: "Uphill",
    compute: (s, w) =>
      s.grade_pct ? smooth(s.grade_pct, Math.max(w, 5)) : null,
    format: (v) => fmtNum(v, 1),
    axisFormat: (v) => v.toFixed(0),
  },
]

export const CHANNEL_BY_KEY = Object.fromEntries(
  CHANNELS.map((c) => [c.key, c]),
) as Record<MetricKey, ChannelDef>

export function availableChannels(s: ActivityStreams): MetricKey[] {
  return CHANNELS.filter((c) => {
    const v = c.compute(s, 1)
    return v?.some((x) => x != null) ?? false
  }).map((c) => c.key)
}

export const DEFAULT_CHANNELS: MetricKey[] = [
  "pace",
  "hr",
  "power",
  "cadence",
  "elevation",
]
