import type { EChartsCoreOption } from "echarts/core"
import { useMemo } from "react"

import type { FitnessDay } from "@/client"
import { EChart } from "@/components/charts/EChart"
import {
  type ChartPalette,
  FONT_FAMILY,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"
import { fmtDate, fmtHours, fmtKm, fmtNum } from "@/lib/format"

/** Daily running distance on a calendar (sequential blue, empty days neutral). */
export function CalendarHeatmap({
  days,
  palette: p,
  onDayClick,
}: {
  days: FitnessDay[]
  palette: ChartPalette
  onDayClick?: (date: string) => void
}) {
  const last = useMemo(() => days.slice(-371), [days])
  const option = useMemo<EChartsCoreOption>(() => {
    const max = Math.max(5, ...last.map((d) => d.distance_m / 1000))
    const byDate = new Map(last.map((d) => [d.date, d]))
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      tooltip: {
        ...tooltipStyle(p),
        formatter: ({ value }: { value: [string, number] }) => {
          const d = byDate.get(value[0])
          if (!d) return ""
          if (!d.count)
            return (
              tooltipHeader(fmtDate(d.date), p) +
              `<span style="color:${p.textSecondary}">Rest day</span>`
            )
          return (
            tooltipHeader(fmtDate(d.date), p) +
            tooltipRow(
              p.sequential[4],
              `${fmtKm(d.distance_m, 1)} km`,
              `${d.count} run${d.count > 1 ? "s" : ""}`,
              p,
            ) +
            tooltipRow(
              p.sequential[4],
              fmtHours(d.moving_time_s),
              "moving",
              p,
            ) +
            tooltipRow(p.sequential[4], fmtNum(d.load), "load", p)
          )
        },
      },
      visualMap: {
        type: "piecewise",
        show: true,
        orient: "horizontal",
        right: 8,
        bottom: 0,
        itemWidth: 12,
        itemHeight: 12,
        itemGap: 4,
        textStyle: { color: p.textSecondary, fontSize: 10 },
        pieces: [
          { value: 0, color: p.laneFill, label: "Rest" },
          {
            gt: 0,
            lte: max * 0.25,
            color: p.sequential[1],
            label: `< ${Math.round(max * 0.25)} km`,
          },
          { gt: max * 0.25, lte: max * 0.5, color: p.sequential[2] },
          { gt: max * 0.5, lte: max * 0.75, color: p.sequential[4] },
          {
            gt: max * 0.75,
            color: p.sequential[6],
            label: `> ${Math.round(max * 0.75)} km`,
          },
        ],
      },
      calendar: {
        range: [last[0]?.date, last[last.length - 1]?.date],
        top: 22,
        left: 34,
        right: 8,
        bottom: 34,
        cellSize: ["auto", 13],
        splitLine: { show: false },
        itemStyle: {
          borderColor: p.surface,
          borderWidth: 2,
          color: p.laneFill,
        },
        dayLabel: {
          firstDay: 1,
          nameMap: ["S", "M", "T", "W", "T", "F", "S"],
          color: p.textSecondary,
          fontSize: 10,
        },
        monthLabel: { color: p.textSecondary, fontSize: 10 },
        yearLabel: { show: false },
      },
      series: [
        {
          type: "heatmap",
          coordinateSystem: "calendar",
          data: last.map((d) => [d.date, Math.round(d.distance_m / 100) / 10]),
          itemStyle: {
            borderRadius: 3,
            borderColor: p.surface,
            borderWidth: 2,
          },
        },
      ],
    }
  }, [last, p])

  const events = useMemo(
    () =>
      onDayClick
        ? {
            click: (e: { value: [string, number] }) =>
              e.value[1] > 0 && onDayClick(e.value[0]),
          }
        : undefined,
    [onDayClick],
  )
  return (
    <EChart
      option={option}
      style={{ height: 170 }}
      events={events}
      ariaLabel="Training calendar"
    />
  )
}
