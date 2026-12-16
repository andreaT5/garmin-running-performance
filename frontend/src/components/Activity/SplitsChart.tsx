import type { EChartsCoreOption } from "echarts/core"
import { useMemo } from "react"

import type { Split } from "@/client"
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
  fmtDuration,
  fmtNum,
  fmtPace,
  fmtSigned,
  paceSeconds,
} from "@/lib/format"

/**
 * Split deviation from the average pace (diverging: faster = blue, slower =
 * red, zero baseline) with HR per split in a second lane sharing the x axis.
 */
export function SplitsChart({
  splits,
  avgSpeed,
  palette: p,
}: {
  splits: Split[]
  avgSpeed?: number | null
  palette: ChartPalette
}) {
  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const avg = paceSeconds(avgSpeed) ?? 0
    const cats = splits.map((s) =>
      s.distance_m < 990
        ? `${(s.start_m / 1000 + s.distance_m / 1000).toFixed(2)}`
        : `${s.index + 1}`,
    )
    const dev = splits.map((s) => {
      const pace = paceSeconds(s.avg_speed_mps)
      return pace == null ? null : pace - avg
    })
    const hasHr = splits.some((s) => s.avg_hr != null)
    const maxAbs = Math.max(5, ...dev.map((d) => Math.abs(d ?? 0)))
    const colour = (d: number) => {
      const t = Math.min(1, Math.abs(d) / maxAbs)
      const ramp = d < 0 ? p.diverging.neg : p.diverging.pos
      if (Math.abs(d) < 1) return p.diverging.mid
      // stronger colour for bigger deviations
      return d < 0
        ? ramp[t > 0.66 ? 0 : t > 0.33 ? 1 : 2]
        : ramp[t > 0.66 ? 2 : t > 0.33 ? 1 : 0]
    }
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      grid: [
        { left: 52, right: 12, top: 18, height: hasHr ? 150 : 190 },
        ...(hasHr ? [{ left: 52, right: 12, top: 196, height: 70 }] : []),
      ],
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        ...tooltipStyle(p),
        formatter: (params: Array<{ dataIndex: number }>) => {
          const i = params[0]?.dataIndex
          if (i == null) return ""
          const s = splits[i]
          const d = dev[i]
          return (
            tooltipHeader(
              `Km ${s.index + 1} · ${fmtDuration(s.duration_s)}`,
              p,
            ) +
            tooltipRow(colour(d ?? 0), fmtPace(s.avg_speed_mps), "pace", p) +
            tooltipRow(
              colour(d ?? 0),
              `${fmtSigned(d)} s/km`,
              "vs average",
              p,
            ) +
            tooltipRow(p.metric.gap, fmtPace(s.gap_speed_mps), "GAP", p) +
            (s.avg_hr != null
              ? tooltipRow(p.metric.hr, `${fmtNum(s.avg_hr)} bpm`, "HR", p)
              : "") +
            (s.elevation_delta_m != null
              ? tooltipRow(
                  p.metric.elevation,
                  `${fmtSigned(s.elevation_delta_m)} m`,
                  "elevation",
                  p,
                )
              : "")
          )
        },
      },
      xAxis: [
        {
          type: "category",
          data: cats,
          gridIndex: 0,
          ...axis,
          axisLabel: { ...axis.axisLabel, show: !hasHr },
          splitLine: { show: false },
        },
        ...(hasHr
          ? [
              {
                type: "category",
                data: cats,
                gridIndex: 1,
                ...axis,
                name: "km",
                nameLocation: "end",
                nameGap: 4,
                splitLine: { show: false },
              },
            ]
          : []),
      ],
      yAxis: [
        {
          type: "value",
          gridIndex: 0,
          inverse: true,
          min: -maxAbs * 1.15,
          max: maxAbs * 1.15,
          ...axis,
          name: "s/km vs avg (faster ↑)",
          nameTextStyle: { ...axis.nameTextStyle, align: "left" },
          axisLabel: {
            ...axis.axisLabel,
            formatter: (v: number) => fmtSigned(v),
          },
          splitNumber: 4,
        },
        ...(hasHr
          ? [
              {
                type: "value",
                gridIndex: 1,
                scale: true,
                splitNumber: 2,
                ...axis,
                name: "HR",
                nameTextStyle: { ...axis.nameTextStyle, align: "left" },
              },
            ]
          : []),
      ],
      series: [
        {
          type: "bar",
          xAxisIndex: 0,
          yAxisIndex: 0,
          barMaxWidth: 28,
          data: dev.map((d) => ({
            value: d,
            itemStyle: {
              color: colour(d ?? 0),
              borderRadius: (d ?? 0) < 0 ? [4, 4, 0, 0] : [0, 0, 4, 4],
            },
          })),
          markLine: {
            silent: true,
            symbol: "none",
            label: {
              formatter: `avg ${fmtPace(avgSpeed)}`,
              color: p.textSecondary,
              fontSize: 10,
              position: "insideEndTop",
            },
            lineStyle: { color: p.axis, type: "solid", width: 1 },
            data: [{ yAxis: 0 }],
          },
        },
        ...(hasHr
          ? [
              {
                type: "line",
                xAxisIndex: 1,
                yAxisIndex: 1,
                data: splits.map((s) => s.avg_hr ?? null),
                lineStyle: { color: p.metric.hr, width: 2 },
                itemStyle: {
                  color: p.metric.hr,
                  borderColor: p.surface,
                  borderWidth: 2,
                },
                symbolSize: 8,
              },
            ]
          : []),
      ],
    }
  }, [splits, avgSpeed, p])

  if (!splits.length) return null
  return (
    <EChart
      option={option}
      style={{ height: 290 }}
      ariaLabel="Split pace deviation"
    />
  )
}
