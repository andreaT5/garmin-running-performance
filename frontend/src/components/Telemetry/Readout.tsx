import type { ActivityStreams, LapPublic } from "@/client"
import type { ChartPalette, MetricKey } from "@/components/charts/palette"
import { fmtDuration } from "@/lib/format"
import type { Num } from "@/lib/telemetry"
import { CHANNEL_BY_KEY } from "./channels"
import { useCursor } from "./store"

interface Props {
  streams: ActivityStreams
  laps: LapPublic[]
  channels: MetricKey[]
  values: Partial<Record<MetricKey, Num[]>>
  palette: ChartPalette
}

/** Live "dash" with every channel's value at the cursor position. */
export function Readout({ streams, laps, channels, values, palette }: Props) {
  const { index } = useCursor()
  const has = index != null
  const lapNo = has
    ? laps.findIndex(
        (l) =>
          streams.time_s[index] >= l.start_offset_s &&
          streams.time_s[index] <= l.end_offset_s,
      )
    : -1

  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(104px,1fr))] gap-px overflow-hidden rounded-lg border bg-border">
      <Cell
        label="Distance"
        value={has ? (streams.distance_m[index] / 1000).toFixed(2) : "--"}
        unit="km"
      />
      <Cell
        label="Time"
        value={has ? fmtDuration(streams.time_s[index]) : "--"}
      />
      <Cell label="Lap" value={lapNo >= 0 ? String(lapNo + 1) : "--"} />
      {channels.map((k) => {
        const def = CHANNEL_BY_KEY[k]
        const v = has ? values[k]?.[index] : null
        return (
          <Cell
            key={k}
            label={def.label}
            value={v == null ? "--" : def.format(v)}
            unit={def.unit}
            color={palette.metric[k]}
          />
        )
      })}
    </div>
  )
}

function Cell({
  label,
  value,
  unit,
  color,
}: {
  label: string
  value: string
  unit?: string
  color?: string
}) {
  return (
    <div className="flex min-w-0 flex-col bg-card px-3 py-2">
      <span className="flex items-center gap-1.5 truncate text-[11px] uppercase tracking-wide text-muted-foreground">
        {color && (
          <span
            aria-hidden
            className="inline-block h-0.5 w-3 rounded-full"
            style={{ background: color }}
          />
        )}
        {label}
      </span>
      <span className="truncate font-mono text-lg font-semibold tabular-nums leading-tight">
        {value}
        {unit && value !== "--" && (
          <span className="ml-1 text-xs font-normal text-muted-foreground">
            {unit}
          </span>
        )}
      </span>
    </div>
  )
}
