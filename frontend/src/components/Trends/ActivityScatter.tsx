import { useNavigate } from "@tanstack/react-router"
import type { EChartsCoreOption } from "echarts/core"
import { useMemo } from "react"

import type { ActivityPoint } from "@/client"
import { EChart } from "@/components/charts/EChart"
import {
  axisStyle,
  type ChartPalette,
  esc,
  FONT_FAMILY,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"
import {
  fmtDate,
  fmtKm,
  fmtNum,
  fmtPaceSec,
  fmtShortDate,
  WORKOUT_LABELS,
  WORKOUT_TYPES,
} from "@/lib/format"

export type PointMetric =
  | "efficiency_factor"
  | "gap"
  | "avg_hr"
  | "decoupling_pct"
  | "vo2max_estimate"
  | "avg_cadence_spm"
  | "training_load"

export const POINT_METRICS: Record<
  PointMetric,
  {
    label: string
    get: (p: ActivityPoint) => number | null | undefined
    fmt: (v: number) => string
    inverse?: boolean
    hint: string
  }
> = {
  efficiency_factor: {
    label: "Efficiency",
    get: (p) => p.efficiency_factor,
    fmt: (v) => v.toFixed(2),
    hint: "GAP (m/min) per heartbeat — rising = aerobic fitness improving",
  },
  gap: {
    label: "GAP",
    get: (p) => (p.gap_speed_mps ? 1000 / p.gap_speed_mps : null),
    fmt: (v) => fmtPaceSec(v),
    inverse: true,
    hint: "Grade-adjusted pace per run",
  },
  avg_hr: {
    label: "Avg HR",
    get: (p) => p.avg_hr,
    fmt: (v) => fmtNum(v),
    hint: "Average heart rate",
  },
  decoupling_pct: {
    label: "Decoupling",
    get: (p) => p.decoupling_pct,
    fmt: (v) => `${v.toFixed(1)}%`,
    hint: "Pace:HR drift — under 5% on long runs means durable aerobic endurance",
  },
  vo2max_estimate: {
    label: "VO₂max",
    get: (p) => p.vo2max_estimate,
    fmt: (v) => v.toFixed(1),
    hint: "Per-run VO₂max estimate",
  },
  avg_cadence_spm: {
    label: "Cadence",
    get: (p) => p.avg_cadence_spm,
    fmt: (v) => fmtNum(v),
    hint: "Average cadence (steps/min)",
  },
  training_load: {
    label: "Load",
    get: (p) => p.training_load,
    fmt: (v) => fmtNum(v),
    hint: "Training load per run",
  },
}

/** Rolling median over a time window (days), evaluated at each point. */
function rollingMedian(
  xs: number[],
  ys: number[],
  windowDays: number,
): Array<[number, number]> {
  const out: Array<[number, number]> = []
  const w = windowDays * 86400000
  let lo = 0
  for (let i = 0; i < xs.length; i++) {
    while (xs[lo] < xs[i] - w) lo++
    const win = ys.slice(lo, i + 1).sort((a, b) => a - b)
    if (win.length >= 3) out.push([xs[i], win[Math.floor(win.length / 2)]])
  }
  return out
}

export function ActivityScatter({
  points,
  metric,
  palette: p,
  height = 320,
}: {
  points: ActivityPoint[]
  metric: PointMetric
  palette: ChartPalette
  height?: number
}) {
  const navigate = useNavigate()
  const def = POINT_METRICS[metric]
  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const valid = points
      .map((pt) => ({
        pt,
        v: def.get(pt),
        t: new Date(pt.start_time).getTime(),
      }))
      .filter(
        (x): x is { pt: ActivityPoint; v: number; t: number } =>
          x.v != null && Number.isFinite(x.v),
      )
      .sort((a, b) => a.t - b.t)
    const trend = rollingMedian(
      valid.map((x) => x.t),
      valid.map((x) => x.v),
      42,
    )
    const types = WORKOUT_TYPES.filter((t) =>
      valid.some((x) => x.pt.workout_type === t),
    )
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      grid: { left: 52, right: 14, top: 36, bottom: 28 },
      legend: {
        top: 0,
        left: 0,
        itemWidth: 10,
        itemHeight: 10,
        textStyle: { color: p.textSecondary, fontSize: 11 },
        data: [...types.map((t) => WORKOUT_LABELS[t]), "6-week trend"],
      },
      xAxis: {
        type: "time",
        ...axis,
        axisLabel: {
          ...axis.axisLabel,
          formatter: (v: number) => fmtShortDate(new Date(v)),
          hideOverlap: true,
        },
        splitLine: { show: false },
      },
      yAxis: {
        type: "value",
        scale: true,
        inverse: def.inverse,
        ...axis,
        axisLine: { show: false },
        axisLabel: { ...axis.axisLabel, formatter: def.fmt },
      },
      tooltip: {
        trigger: "item",
        ...tooltipStyle(p),
        formatter: (e: {
          seriesName: string
          data: { pt?: ActivityPoint; value: [number, number] }
        }) => {
          const pt = e.data?.pt
          if (!pt)
            return (
              tooltipHeader(fmtDate(new Date(e.data.value[0])), p) +
              tooltipRow(p.text, def.fmt(e.data.value[1]), "6-week median", p)
            )
          return (
            tooltipHeader(`${fmtDate(pt.start_time)} · ${esc(pt.name)}`, p) +
            tooltipRow(
              p.workout[pt.workout_type] ?? p.axis,
              def.fmt(e.data.value[1]),
              def.label,
              p,
            ) +
            tooltipRow(
              p.axis,
              `${fmtKm(pt.distance_m, 1)} km`,
              WORKOUT_LABELS[pt.workout_type] ?? "",
              p,
            ) +
            `<div style="color:${p.textSecondary};font-size:11px;margin-top:4px">Click to open</div>`
          )
        },
      },
      series: [
        ...types.map((t) => ({
          name: WORKOUT_LABELS[t],
          type: "scatter",
          symbolSize: (_: unknown, params: { data: { pt: ActivityPoint } }) =>
            Math.max(7, Math.min(16, 5 + params.data.pt.distance_m / 2500)),
          itemStyle: {
            color: p.workout[t],
            borderColor: p.surface,
            borderWidth: 1.5,
            opacity: 0.9,
          },
          emphasis: { scale: 1.4 },
          data: valid
            .filter((x) => x.pt.workout_type === t)
            .map((x) => ({ value: [x.t, x.v], pt: x.pt })),
        })),
        {
          name: "6-week trend",
          type: "line",
          data: trend.map((v) => ({ value: v })),
          showSymbol: false,
          smooth: 0.3,
          lineStyle: { color: p.text, width: 2, opacity: 0.75 },
          itemStyle: { color: p.text },
          z: 1,
        },
      ],
    }
  }, [points, def, p])

  const events = useMemo(
    () => ({
      click: (e: { data?: { pt?: ActivityPoint } }) => {
        const id = e.data?.pt?.id
        if (id)
          navigate({
            to: "/activities/$activityId",
            params: { activityId: id },
          })
      },
    }),
    [navigate],
  )
  return (
    <EChart
      option={option}
      style={{ height }}
      events={events}
      ariaLabel={`${def.label} per activity over time`}
    />
  )
}
