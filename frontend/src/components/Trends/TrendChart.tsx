import type { EChartsCoreOption } from "echarts/core"
import { useMemo } from "react"

import { EChart } from "@/components/charts/EChart"
import {
  axisStyle,
  type ChartPalette,
  FONT_FAMILY,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"

export interface TrendSeries {
  name: string
  color: string
  values: Array<number | null>
  type?: "line" | "bar"
  stack?: string
  dashed?: boolean
  area?: boolean
}

interface Props {
  labels: string[]
  /** Formatted x label for the tooltip header. */
  headerFor: (index: number) => string
  axisLabel: (label: string) => string
  series: TrendSeries[]
  format: (v: number) => string
  axisFormat?: (v: number) => string
  inverse?: boolean
  palette: ChartPalette
  group?: string
  height?: number
  /** Extra tooltip rows for this bucket (e.g. counts). */
  extra?: (index: number) => string
  percent?: boolean
  onClick?: (index: number) => void
  legend?: boolean
}

/** One measure per chart (no dual axes); charts in a group share the hover. */
export function TrendChart({
  labels,
  headerFor,
  axisLabel,
  series,
  format,
  axisFormat,
  inverse,
  palette: p,
  group,
  height = 220,
  extra,
  percent,
  onClick,
  legend,
}: Props) {
  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const hasBar = series.some((s) => s.type === "bar")
    const showLegend = legend ?? series.length > 1
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      grid: { left: 52, right: 14, top: showLegend ? 34 : 14, bottom: 28 },
      legend: showLegend
        ? {
            top: 0,
            left: 0,
            icon: "roundRect",
            itemWidth: 12,
            itemHeight: 3,
            textStyle: { color: p.textSecondary, fontSize: 11 },
            data: series.map((s) => s.name),
          }
        : undefined,
      xAxis: {
        type: "category",
        data: labels,
        boundaryGap: hasBar,
        ...axis,
        axisLabel: {
          ...axis.axisLabel,
          formatter: axisLabel,
          hideOverlap: true,
        },
        splitLine: { show: false },
      },
      yAxis: {
        type: "value",
        scale: !hasBar && !percent,
        inverse,
        max: percent ? 100 : undefined,
        splitNumber: 4,
        ...axis,
        axisLine: { show: false },
        axisLabel: { ...axis.axisLabel, formatter: axisFormat ?? format },
      },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: hasBar ? "shadow" : "line" },
        ...tooltipStyle(p),
        confine: true,
        formatter: (params: Array<{ dataIndex: number }>) => {
          const i = params[0]?.dataIndex
          if (i == null) return ""
          let html = tooltipHeader(headerFor(i), p)
          for (const s of series) {
            const v = s.values[i]
            if (v == null && s.stack) continue
            html += tooltipRow(s.color, v == null ? "--" : format(v), s.name, p)
          }
          return html + (extra?.(i) ?? "")
        },
      },
      series: series.map((s) => ({
        name: s.name,
        type: s.type ?? "line",
        stack: s.stack,
        data: s.values,
        connectNulls: true,
        showSymbol: (s.type ?? "line") === "line" && labels.length < 40,
        symbolSize: 6,
        barMaxWidth: 22,
        lineStyle: {
          width: 2,
          color: s.color,
          type: s.dashed ? [4, 3] : "solid",
        },
        itemStyle: {
          color: s.color,
          borderColor: s.type === "bar" ? p.surface : s.color,
          borderWidth: s.type === "bar" && s.stack ? 1 : 0,
          borderRadius: s.type === "bar" && !s.stack ? [4, 4, 0, 0] : 0,
        },
        areaStyle: s.area ? { color: s.color, opacity: 0.12 } : undefined,
        emphasis: { disabled: true },
      })),
    }
  }, [
    labels,
    headerFor,
    axisLabel,
    series,
    format,
    axisFormat,
    inverse,
    p,
    extra,
    percent,
    legend,
  ])

  const events = useMemo(
    () =>
      onClick
        ? { click: (e: { dataIndex: number }) => onClick(e.dataIndex) }
        : undefined,
    [onClick],
  )

  return (
    <EChart
      option={option}
      style={{ height }}
      group={group}
      events={events}
      ariaLabel={series.map((s) => s.name).join(", ")}
    />
  )
}
