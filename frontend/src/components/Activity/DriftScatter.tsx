import type { EChartsCoreOption } from "echarts/core"
import { useMemo } from "react"

import type { ActivityStreams } from "@/client"
import { EChart } from "@/components/charts/EChart"
import {
  axisStyle,
  type ChartPalette,
  FONT_FAMILY,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"
import { fmtDuration, fmtPaceSec } from "@/lib/format"
import { robustRange, smooth } from "@/lib/telemetry"

/**
 * GAP vs heart rate, one dot every few seconds, coloured by elapsed time
 * (sequential ramp). Points drifting right over time = cardiac drift.
 */
export function DriftScatter({
  streams,
  palette: p,
}: {
  streams: ActivityStreams
  palette: ChartPalette
}) {
  const data = useMemo(() => {
    const hr = streams.heart_rate
    const spd = streams.gap_speed_mps ?? streams.speed_mps
    if (!hr || !spd) return []
    const s = smooth(spd, 15)
    const h = smooth(hr, 15)
    const out: Array<[number, number, number]> = []
    const step = Math.max(1, Math.floor(streams.time_s.length / 900))
    for (let i = 0; i < streams.time_s.length; i += step) {
      const v = s[i]
      const b = h[i]
      if (!streams.moving[i] || v == null || b == null || v < 1.5) continue
      out.push([1000 / v, b, streams.time_s[i]])
    }
    return out
  }, [streams])

  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const maxT = data.length ? data[data.length - 1][2] : 1
    const xr = robustRange(
      data.map((d) => d[0]),
      0.02,
      0.98,
      0.06,
    )
    const yr = robustRange(
      data.map((d) => d[1]),
      0.02,
      0.99,
      0.06,
    )
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      grid: { left: 48, right: 16, top: 16, bottom: 72 },
      xAxis: {
        type: "value",
        inverse: true,
        scale: true,
        min: xr?.[0],
        max: xr?.[1],
        name: "GAP /km (faster →)",
        nameLocation: "middle",
        nameGap: 26,
        ...axis,
        axisLabel: {
          ...axis.axisLabel,
          showMinLabel: false,
          showMaxLabel: false,
          formatter: (v: number) => fmtPaceSec(v),
        },
      },
      yAxis: {
        type: "value",
        scale: true,
        min: yr ? Math.floor(yr[0]) : undefined,
        max: yr ? Math.ceil(yr[1]) : undefined,
        name: "bpm",
        ...axis,
        axisLabel: {
          ...axis.axisLabel,
          showMinLabel: false,
          showMaxLabel: false,
        },
      },
      visualMap: {
        type: "continuous",
        dimension: 2,
        min: 0,
        max: maxT,
        orient: "horizontal",
        left: "center",
        bottom: 0,
        itemHeight: 140,
        itemWidth: 8,
        calculable: false,
        text: [fmtDuration(maxT), "start"],
        textStyle: { color: p.textSecondary, fontSize: 10 },
        inRange: { color: p.sequential.slice(1) },
      },
      tooltip: {
        trigger: "item",
        ...tooltipStyle(p),
        formatter: ({ value }: { value: [number, number, number] }) =>
          tooltipHeader(fmtDuration(value[2]), p) +
          tooltipRow(p.metric.gap, fmtPaceSec(value[0]), "GAP /km", p) +
          tooltipRow(p.metric.hr, `${Math.round(value[1])}`, "bpm", p),
      },
      series: [
        {
          type: "scatter",
          data,
          symbolSize: 5,
          itemStyle: { opacity: 0.85 },
          large: true,
        },
      ],
    }
  }, [data, p])

  if (data.length < 20)
    return (
      <p className="text-sm text-muted-foreground">
        Needs heart-rate and speed data.
      </p>
    )
  return (
    <EChart
      option={option}
      style={{ height: 290 }}
      ariaLabel="GAP versus heart rate scatter"
    />
  )
}
