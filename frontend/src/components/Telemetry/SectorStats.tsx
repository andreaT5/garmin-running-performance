import { Crosshair, RotateCcw } from "lucide-react"
import { useMemo } from "react"

import type { ActivityStreams } from "@/client"
import { Button } from "@/components/ui/button"
import {
  fmtDuration,
  fmtKm,
  fmtNum,
  fmtPace,
  fmtSigned,
  paceSeconds,
} from "@/lib/format"
import { rangeStats } from "@/lib/telemetry"
import { cn } from "@/lib/utils"
import { useRange, useTelemetryStore } from "./store"

/** Sector analysis for the zoomed / selected range vs the whole activity. */
export function SectorStats({ streams }: { streams: ActivityStreams }) {
  const store = useTelemetryStore()
  const range = useRange()
  const whole = useMemo(
    () => rangeStats(streams, 0, streams.time_s.length - 1),
    [streams],
  )
  const sector = useMemo(
    () => (range ? rangeStats(streams, range[0], range[1]) : null),
    [streams, range],
  )

  if (!sector || !range) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">
        <Crosshair className="size-5" />
        <p>
          <span className="font-medium text-foreground">Sector analysis</span>
          <br />
          Drag across the telemetry (or use the slider, laps and splits) to
          analyse any portion of the run.
        </p>
      </div>
    )
  }

  const paceDelta =
    sector.avg_speed && whole.avg_speed
      ? (paceSeconds(sector.avg_speed) ?? 0) -
        (paceSeconds(whole.avg_speed) ?? 0)
      : null

  const rows: Array<{
    label: string
    value: string
    delta?: string
    better?: boolean | null
  }> = [
    { label: "Distance", value: `${fmtKm(sector.distance_m)} km` },
    { label: "Moving time", value: fmtDuration(sector.moving_s) },
    {
      label: "Avg pace",
      value: fmtPace(sector.avg_speed),
      delta: paceDelta != null ? `${fmtSigned(paceDelta)} s/km` : undefined,
      better: paceDelta != null ? paceDelta < 0 : null,
    },
    { label: "GAP", value: fmtPace(sector.avg_gap) },
    {
      label: "Avg HR",
      value: `${fmtNum(sector.avg_hr)} bpm`,
      delta:
        sector.avg_hr && whole.avg_hr
          ? `${fmtSigned(sector.avg_hr - whole.avg_hr)}`
          : undefined,
    },
    { label: "Max HR", value: `${fmtNum(sector.max_hr)} bpm` },
    {
      label: "Avg power",
      value: `${fmtNum(sector.avg_power)} W`,
      delta:
        sector.avg_power && whole.avg_power
          ? `${fmtSigned(sector.avg_power - whole.avg_power)}`
          : undefined,
    },
    { label: "Cadence", value: `${fmtNum(sector.avg_cadence)} spm` },
    { label: "Stride", value: `${fmtNum(sector.avg_stride, 2)} m` },
    {
      label: "Elev. +/−",
      value: `+${fmtNum(sector.elevation_gain)} / −${fmtNum(sector.elevation_loss)} m`,
    },
    { label: "Avg grade", value: `${fmtNum(sector.avg_grade, 1)} %` },
    {
      label: "Efficiency",
      value: fmtNum(sector.efficiency, 2),
      delta:
        sector.efficiency && whole.efficiency
          ? `${fmtSigned(((sector.efficiency - whole.efficiency) / whole.efficiency) * 100, 1)}%`
          : undefined,
      better:
        sector.efficiency && whole.efficiency
          ? sector.efficiency > whole.efficiency
          : null,
    },
  ]

  return (
    <div className="flex h-full flex-col gap-2 rounded-lg border bg-card p-3">
      <div className="flex items-center justify-between gap-2">
        <div>
          <p className="text-sm font-semibold">Sector analysis</p>
          <p className="text-xs text-muted-foreground tabular-nums">
            {fmtKm(streams.distance_m[range[0]])} →{" "}
            {fmtKm(streams.distance_m[range[1]])} km · deltas vs whole run
          </p>
        </div>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => store.requestZoom(null)}
        >
          <RotateCcw className="size-3.5" /> Reset
        </Button>
      </div>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1.5 text-sm sm:grid-cols-2 lg:grid-cols-1">
        {rows.map((r) => (
          <div
            key={r.label}
            className="flex items-baseline justify-between gap-2"
          >
            <dt className="text-muted-foreground text-xs">{r.label}</dt>
            <dd className="text-right font-medium tabular-nums">
              {r.value}
              {r.delta && (
                <span
                  className={cn(
                    "ml-1.5 text-xs",
                    r.better === true &&
                      "text-emerald-600 dark:text-emerald-400",
                    r.better === false && "text-amber-600 dark:text-amber-400",
                    r.better == null && "text-muted-foreground",
                  )}
                >
                  {r.delta}
                </span>
              )}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  )
}
