import { ZoomIn } from "lucide-react"

import type { ActivityStreams, LapPublic, Split } from "@/client"
import { useTelemetryStore } from "@/components/Telemetry/store"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import {
  fmtDuration,
  fmtNum,
  fmtPace,
  fmtSigned,
  paceSeconds,
} from "@/lib/format"
import { nearestIndex } from "@/lib/telemetry"

interface Row {
  key: string
  label: string
  distance_m: number
  duration_s: number
  avg_speed_mps?: number | null
  gap_speed_mps?: number | null
  avg_hr?: number | null
  max_hr?: number | null
  avg_cadence_spm?: number | null
  avg_power_w?: number | null
  elevation?: string
  startTime: number
  endTime: number
  intensity?: string | null
}

export function lapRows(laps: LapPublic[]): Row[] {
  return laps.map((l) => ({
    key: `lap-${l.lap_index}`,
    label: String(l.lap_index + 1),
    distance_m: l.distance_m,
    duration_s: l.moving_time_s || l.duration_s,
    avg_speed_mps: l.avg_speed_mps,
    gap_speed_mps: l.gap_speed_mps,
    avg_hr: l.avg_hr,
    max_hr: l.max_hr,
    avg_cadence_spm: l.avg_cadence_spm,
    avg_power_w: l.avg_power_w,
    elevation:
      l.elevation_gain_m != null
        ? `+${fmtNum(l.elevation_gain_m)}/−${fmtNum(l.elevation_loss_m)}`
        : undefined,
    startTime: l.start_offset_s,
    endTime: l.end_offset_s,
    intensity: l.intensity,
  }))
}

export function splitRows(splits: Split[]): Row[] {
  return splits.map((s) => ({
    key: `split-${s.index}`,
    label: `${s.index + 1}`,
    distance_m: s.distance_m,
    duration_s: s.duration_s,
    avg_speed_mps: s.avg_speed_mps,
    gap_speed_mps: s.gap_speed_mps,
    avg_hr: s.avg_hr,
    avg_cadence_spm: s.avg_cadence_spm,
    avg_power_w: s.avg_power_w,
    elevation:
      s.elevation_delta_m != null
        ? `${fmtSigned(s.elevation_delta_m)}`
        : undefined,
    startTime: s.start_s,
    endTime: s.start_s + s.duration_s,
  }))
}

/** Laps / splits table. Click a row to zoom the telemetry onto it. */
export function SegmentTable({
  rows,
  streams,
  avgSpeed,
  barColor,
}: {
  rows: Row[]
  streams: ActivityStreams
  avgSpeed?: number | null
  barColor: string
}) {
  const store = useTelemetryStore()
  const speeds = rows.map((r) => r.avg_speed_mps ?? 0).filter((v) => v > 0)
  const maxSpeed = Math.max(...speeds, 0.1)
  const minSpeed = Math.min(...speeds, maxSpeed)
  const avgPace = paceSeconds(avgSpeed)
  const hasPower = rows.some((r) => r.avg_power_w != null)
  const hasHr = rows.some((r) => r.avg_hr != null)

  const zoom = (r: Row) => {
    const i0 = nearestIndex(streams.time_s, r.startTime)
    const i1 = nearestIndex(streams.time_s, r.endTime)
    store.requestZoom([i0, Math.max(i1, i0 + 1)])
    document
      .getElementById("telemetry")
      ?.scrollIntoView({ behavior: "smooth", block: "start" })
  }

  return (
    <div className="max-h-[420px] overflow-auto rounded-lg border">
      <Table>
        <TableHeader className="sticky top-0 z-[1] bg-card">
          <TableRow>
            <TableHead className="w-10">#</TableHead>
            <TableHead className="text-right">Dist</TableHead>
            <TableHead className="text-right">Time</TableHead>
            <TableHead className="min-w-[150px]">Pace</TableHead>
            <TableHead className="text-right">GAP</TableHead>
            {hasHr && <TableHead className="text-right">HR</TableHead>}
            <TableHead className="text-right">Cad</TableHead>
            {hasPower && <TableHead className="text-right">Power</TableHead>}
            <TableHead className="text-right">Elev</TableHead>
            <TableHead className="w-8" />
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((r) => {
            const pace = paceSeconds(r.avg_speed_mps)
            const delta =
              pace != null && avgPace != null ? pace - avgPace : null
            const w =
              r.avg_speed_mps && maxSpeed > minSpeed
                ? 25 +
                  (75 * (r.avg_speed_mps - minSpeed)) / (maxSpeed - minSpeed)
                : 50
            return (
              <TableRow
                key={r.key}
                className="cursor-pointer tabular-nums"
                onClick={() => zoom(r)}
                title="Zoom telemetry to this segment"
              >
                <TableCell className="font-medium">{r.label}</TableCell>
                <TableCell className="text-right">
                  {(r.distance_m / 1000).toFixed(2)}
                </TableCell>
                <TableCell className="text-right">
                  {fmtDuration(r.duration_s)}
                </TableCell>
                <TableCell>
                  <div className="flex items-center gap-2">
                    <span className="w-11 font-medium">
                      {fmtPace(r.avg_speed_mps, false)}
                    </span>
                    <span className="relative h-2 flex-1 overflow-hidden rounded-sm bg-muted">
                      <span
                        className="absolute inset-y-0 left-0 rounded-r-sm"
                        style={{
                          width: `${w}%`,
                          background: barColor,
                          opacity: 0.85,
                        }}
                      />
                    </span>
                    {delta != null && (
                      <span className="w-9 text-right text-[11px] text-muted-foreground">
                        {fmtSigned(delta)}
                      </span>
                    )}
                  </div>
                </TableCell>
                <TableCell className="text-right">
                  {fmtPace(r.gap_speed_mps, false)}
                </TableCell>
                {hasHr && (
                  <TableCell className="text-right">
                    {fmtNum(r.avg_hr)}
                    {r.max_hr != null && (
                      <span className="text-muted-foreground">
                        {" "}
                        / {fmtNum(r.max_hr)}
                      </span>
                    )}
                  </TableCell>
                )}
                <TableCell className="text-right">
                  {fmtNum(r.avg_cadence_spm)}
                </TableCell>
                {hasPower && (
                  <TableCell className="text-right">
                    {fmtNum(r.avg_power_w)}
                  </TableCell>
                )}
                <TableCell className="text-right">
                  {r.elevation ?? "--"}
                </TableCell>
                <TableCell>
                  <ZoomIn
                    className="size-3.5 text-muted-foreground"
                    aria-hidden
                  />
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>
    </div>
  )
}
