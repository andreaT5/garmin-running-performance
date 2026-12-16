import type { EChartsCoreOption } from "echarts/core"
import { useMemo } from "react"

import type { ZoneBand } from "@/client"
import { EChart } from "@/components/charts/EChart"
import {
  axisStyle,
  type ChartPalette,
  FONT_FAMILY,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"
import { fmtDuration, fmtHours } from "@/lib/format"

interface Props {
  seconds: number[]
  bands: ZoneBand[]
  formatBand: (b: ZoneBand) => string
  palette: ChartPalette
  height?: number
}

/** Horizontal bars, one per zone, sequential blue ramp (intensity = magnitude). */
export function ZoneBars({
  seconds,
  bands,
  formatBand,
  palette: p,
  height = 190,
}: Props) {
  const total = seconds.reduce((a, b) => a + b, 0)
  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const cats = bands.map((b) => `Z${b.zone}`)
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      grid: { left: 36, right: 96, top: 4, bottom: 4 },
      xAxis: { type: "value", show: false, max: Math.max(...seconds, 1) },
      yAxis: {
        type: "category",
        data: cats,
        inverse: true,
        ...axis,
        axisLine: { show: false },
        splitLine: { show: false },
      },
      tooltip: {
        trigger: "item",
        ...tooltipStyle(p),
        formatter: ({ dataIndex }: { dataIndex: number }) => {
          const b = bands[dataIndex]
          const s = seconds[dataIndex] ?? 0
          return (
            tooltipHeader(`Z${b.zone} · ${b.name} · ${formatBand(b)}`, p) +
            tooltipRow(p.zones[dataIndex], fmtDuration(s), "time", p) +
            tooltipRow(
              p.zones[dataIndex],
              `${total ? ((s / total) * 100).toFixed(1) : "0"}%`,
              "of moving time",
              p,
            )
          )
        },
      },
      series: [
        {
          type: "bar",
          barWidth: "62%",
          data: seconds.map((s, i) => ({
            value: s,
            itemStyle: { color: p.zones[i], borderRadius: [0, 4, 4, 0] },
          })),
          label: {
            show: true,
            position: "right",
            color: p.textSecondary,
            fontSize: 11,
            formatter: ({ value }: { value: number }) =>
              `${total ? Math.round((value / total) * 100) : 0}% · ${fmtHours(value)}`,
          },
          emphasis: { itemStyle: { opacity: 0.85 } },
        },
      ],
    }
  }, [seconds, bands, formatBand, p, total])

  if (!total) {
    return <p className="text-sm text-muted-foreground">No data</p>
  }

  return (
    <div>
      <EChart option={option} style={{ height }} ariaLabel="Time in zones" />
      <ul className="mt-1 grid grid-cols-1 gap-0.5 text-[11px] text-muted-foreground">
        {bands.map((b, i) => (
          <li key={b.zone} className="flex items-center gap-2">
            <span
              aria-hidden
              className="inline-block size-2 rounded-sm"
              style={{ background: p.zones[i] }}
            />
            <span className="font-medium text-foreground">Z{b.zone}</span>
            <span>{b.name}</span>
            <span className="ml-auto tabular-nums">{formatBand(b)}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}
