import { useNavigate } from "@tanstack/react-router"
import type { EChartsCoreOption } from "echarts/core"
import { useMemo } from "react"

import type { BestEffortRecord, MeanMaxCurves } from "@/client"
import { EChart } from "@/components/charts/EChart"
import {
  axisStyle,
  type ChartPalette,
  FONT_FAMILY,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"
import {
  fmtDate,
  fmtDuration,
  fmtNum,
  fmtPaceSec,
  fmtShortDate,
} from "@/lib/format"

export function fmtSpan(seconds: number): string {
  if (seconds < 60) return `${seconds}s`
  if (seconds < 3600) {
    const m = Math.floor(seconds / 60)
    const r = Math.round(seconds % 60)
    return r ? `${m}m${r.toString().padStart(2, "0")}` : `${m}m`
  }
  const h = Math.floor(seconds / 3600)
  const m = Math.round((seconds % 3600) / 60)
  return m ? `${h}h${m.toString().padStart(2, "0")}` : `${h}h`
}

/**
 * Mean-maximal curve (best average over each duration) for three windows.
 * The durations are roughly geometric, so an evenly spaced category axis
 * reads like a log scale with exact labels. Speed is shown as pace.
 */
export function MeanMaxChart({
  curves,
  kind,
  palette: p,
}: {
  curves: MeanMaxCurves
  kind: "speed" | "power"
  palette: ChartPalette
}) {
  const navigate = useNavigate()
  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const windows = [
      {
        key: "all_time" as const,
        name: "All time",
        color: p.series[0],
        width: 2.2,
      },
      {
        key: "last_365" as const,
        name: "Last 365 days",
        color: p.series[1],
        width: 1.8,
      },
      {
        key: "last_90" as const,
        name: "Last 90 days",
        color: p.series[2],
        width: 1.8,
      },
    ]
    const toY = (v: number) => (kind === "speed" ? 1000 / v : v)
    const durations = [
      ...new Set(
        windows.flatMap((w) => curves[w.key].map((c) => c.duration_s)),
      ),
    ].sort((a, b) => a - b)
    const fmt = (v: number) =>
      kind === "speed" ? `${fmtPaceSec(v)} /km` : `${fmtNum(v)} W`
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      grid: { left: 56, right: 16, top: 36, bottom: 32 },
      legend: {
        top: 0,
        left: 0,
        icon: "roundRect",
        itemWidth: 12,
        itemHeight: 3,
        textStyle: { color: p.textSecondary, fontSize: 11 },
      },
      xAxis: {
        type: "category",
        data: durations.map(String),
        boundaryGap: false,
        ...axis,
        axisLabel: {
          ...axis.axisLabel,
          formatter: (v: string) => fmtSpan(Number(v)),
          hideOverlap: true,
        },
        splitLine: { show: true, lineStyle: { color: p.grid } },
      },
      yAxis: {
        type: "value",
        scale: true,
        inverse: kind === "speed",
        ...axis,
        axisLine: { show: false },
        axisLabel: {
          ...axis.axisLabel,
          formatter: (v: number) =>
            kind === "speed" ? fmtPaceSec(v) : fmtNum(v),
        },
      },
      tooltip: {
        trigger: "axis",
        ...tooltipStyle(p),
        formatter: (
          params: Array<{
            seriesName: string
            color: string
            axisValue: string
            data: { value: [string, number]; date: string } | null
          }>,
        ) => {
          if (!params.length) return ""
          let html = tooltipHeader(
            `Best ${fmtSpan(Number(params[0].axisValue))}`,
            p,
          )
          for (const s of params) {
            if (!s.data) continue
            html += tooltipRow(
              s.color,
              fmt(s.data.value[1]),
              `${s.seriesName} · ${fmtShortDate(s.data.date)}`,
              p,
            )
          }
          return html
        },
      },
      series: windows.map((w) => ({
        name: w.name,
        type: "line",
        showSymbol: false,
        symbolSize: 7,
        lineStyle: { width: w.width, color: w.color },
        itemStyle: { color: w.color },
        connectNulls: true,
        data: durations.map((d) => {
          const c = curves[w.key].find((x) => x.duration_s === d)
          return c
            ? {
                value: [String(d), toY(c.value)],
                date: c.date,
                id: c.activity_id,
              }
            : null
        }),
      })),
    }
  }, [curves, kind, p])

  const events = useMemo(
    () => ({
      click: (e: { data?: { id?: string } }) => {
        if (e.data?.id)
          navigate({
            to: "/activities/$activityId",
            params: { activityId: e.data.id },
          })
      },
    }),
    [navigate],
  )

  if (!curves.all_time.length)
    return <p className="text-sm text-muted-foreground">Not enough data yet.</p>
  return (
    <EChart
      option={option}
      style={{ height: 320 }}
      events={events}
      ariaLabel={`Mean-maximal ${kind} curve`}
    />
  )
}

/** Best time of each month over the distance, with the PR progression as a step line. */
export function ProgressionChart({
  record,
  palette: p,
}: {
  record: BestEffortRecord
  palette: ChartPalette
}) {
  const navigate = useNavigate()
  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const hist = [...record.history].sort((a, b) =>
      a.date.localeCompare(b.date),
    )
    const pr: Array<[number, number]> = []
    let best = Number.POSITIVE_INFINITY
    for (const h of hist) {
      if (h.value < best) {
        best = h.value
        pr.push([new Date(h.date).getTime(), h.value])
      }
    }
    if (pr.length && hist.length)
      pr.push([new Date(hist[hist.length - 1].date).getTime(), best])
    const paceOf = (t: number) => fmtPaceSec(t / (record.distance_m / 1000))
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      grid: { left: 60, right: 16, top: 30, bottom: 30 },
      legend: {
        top: 0,
        left: 0,
        itemWidth: 12,
        itemHeight: 8,
        textStyle: { color: p.textSecondary, fontSize: 11 },
        data: ["Monthly best", "Personal record"],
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
        inverse: true,
        ...axis,
        axisLine: { show: false },
        axisLabel: {
          ...axis.axisLabel,
          formatter: (v: number) => fmtDuration(v),
        },
      },
      tooltip: {
        trigger: "item",
        ...tooltipStyle(p),
        formatter: (e: {
          seriesName: string
          color: string
          value: [number, number]
        }) =>
          tooltipHeader(fmtDate(new Date(e.value[0])), p) +
          tooltipRow(e.color, fmtDuration(e.value[1]), e.seriesName, p) +
          tooltipRow(e.color, `${paceOf(e.value[1])} /km`, "pace", p),
      },
      series: [
        {
          name: "Monthly best",
          type: "scatter",
          symbolSize: 8,
          itemStyle: {
            color: p.series[0],
            opacity: 0.75,
            borderColor: p.surface,
            borderWidth: 1,
          },
          data: hist.map((h) => ({
            value: [new Date(h.date).getTime(), h.value],
            id: h.activity_id,
          })),
        },
        {
          name: "Personal record",
          type: "line",
          step: "end",
          showSymbol: false,
          lineStyle: { color: p.series[5], width: 2 },
          itemStyle: { color: p.series[5] },
          data: pr,
          z: 1,
        },
      ],
    }
  }, [record, p])

  const events = useMemo(
    () => ({
      click: (e: { data?: { id?: string } }) => {
        if (e.data?.id)
          navigate({
            to: "/activities/$activityId",
            params: { activityId: e.data.id },
          })
      },
    }),
    [navigate],
  )
  return (
    <EChart
      option={option}
      style={{ height: 280 }}
      events={events}
      ariaLabel={`${record.label} progression`}
    />
  )
}
