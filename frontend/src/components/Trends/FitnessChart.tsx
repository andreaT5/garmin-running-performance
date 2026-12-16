import type { EChartsCoreOption } from "echarts/core"
import { useMemo } from "react"

import type { FitnessDay } from "@/client"
import { EChart } from "@/components/charts/EChart"
import {
  axisStyle,
  type ChartPalette,
  FONT_FAMILY,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"
import { fmtDate, fmtKm, fmtNum, fmtShortDate, fmtSigned } from "@/lib/format"

const LEFT = 52
const RIGHT = 16
const GAP = 16

export function formLabel(tsb: number): string {
  if (tsb > 5) return "Fresh"
  if (tsb >= -10) return "Neutral"
  if (tsb >= -30) return "Productive"
  return "Overreaching"
}

/**
 * Performance management chart: fitness (CTL) & fatigue (ATL), form (TSB),
 * daily load and acute:chronic workload ratio, stacked on one date axis.
 */
export function FitnessChart({
  days,
  palette: p,
  compact = false,
  onDayClick,
}: {
  days: FitnessDay[]
  palette: ChartPalette
  compact?: boolean
  onDayClick?: (date: string) => void
}) {
  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const dates = days.map((d) => d.date)
    const ctlC = p.series[0]
    const atlC = p.series[1]
    const lanes = compact
      ? [
          { key: "ctl", title: "Fitness & fatigue", h: 120 },
          { key: "tsb", title: "Form", h: 70 },
        ]
      : [
          { key: "ctl", title: "Fitness (CTL) & fatigue (ATL)", h: 170 },
          { key: "tsb", title: "Form (TSB = CTL − ATL)", h: 110 },
          { key: "load", title: "Daily training load", h: 80 },
          { key: "acwr", title: "Acute:chronic workload ratio", h: 90 },
        ]
    const grids: object[] = []
    const xAxes: object[] = []
    const yAxes: object[] = []
    const titles: object[] = []
    const series: object[] = []
    let top = 26
    const tsbMax = Math.max(15, ...days.map((d) => Math.abs(d.tsb)))
    const band = (from: number, to: number, color: string, label: string) => [
      {
        yAxis: from,
        itemStyle: { color, opacity: 0.1 },
        label: {
          show: !compact,
          formatter: label,
          position: "insideRight",
          color: p.textSecondary,
          fontSize: 10,
        },
      },
      { yAxis: to },
    ]

    lanes.forEach((lane, i) => {
      const last = i === lanes.length - 1
      grids.push({ left: LEFT, right: RIGHT, top, height: lane.h })
      titles.push({
        text: lane.title,
        left: LEFT + 6,
        top: top + 2,
        textStyle: { fontSize: 11, fontWeight: 600, color: p.textSecondary },
      })
      xAxes.push({
        type: "category",
        data: dates,
        gridIndex: i,
        boundaryGap: lane.key === "load",
        ...axis,
        axisLabel: {
          ...axis.axisLabel,
          show: last,
          formatter: (v: string) => fmtShortDate(v),
        },
        axisLine: { show: last, lineStyle: { color: p.axis } },
        splitLine: { show: false },
        axisPointer: {
          label: {
            show: last,
            formatter: ({ value }: { value: string }) => fmtDate(value),
            backgroundColor: p.text,
            color: p.surface,
          },
        },
      })
      const y: Record<string, unknown> = {
        type: "value",
        gridIndex: i,
        splitNumber: lane.h > 100 ? 4 : 2,
        ...axis,
        axisLine: { show: false },
      }
      if (lane.key === "tsb")
        Object.assign(y, {
          min: -tsbMax * 1.1,
          max: tsbMax * 1.1,
          axisLabel: {
            ...axis.axisLabel,
            showMinLabel: false,
            showMaxLabel: false,
            formatter: (v: number) => Math.round(v).toString(),
          },
        })
      if (lane.key === "acwr") Object.assign(y, { min: 0, max: 2 })
      yAxes.push(y)

      if (lane.key === "ctl") {
        series.push(
          {
            name: "Fitness (CTL)",
            type: "line",
            xAxisIndex: i,
            yAxisIndex: i,
            data: days.map((d) => d.ctl),
            showSymbol: false,
            lineStyle: { width: 2, color: ctlC },
            itemStyle: { color: ctlC },
            areaStyle: { color: ctlC, opacity: 0.1 },
          },
          {
            name: "Fatigue (ATL)",
            type: "line",
            xAxisIndex: i,
            yAxisIndex: i,
            data: days.map((d) => d.atl),
            showSymbol: false,
            lineStyle: { width: 1.5, color: atlC },
            itemStyle: { color: atlC },
          },
        )
      } else if (lane.key === "tsb") {
        series.push({
          name: "Form (TSB)",
          type: "line",
          xAxisIndex: i,
          yAxisIndex: i,
          data: days.map((d) => d.tsb),
          showSymbol: false,
          lineStyle: { width: 1.5, color: p.text },
          itemStyle: { color: p.text },
          markArea: {
            silent: true,
            data: [
              band(5, tsbMax * 1.1, p.series[0], "Fresh"),
              band(-30, -10, p.status.good, "Productive"),
              band(-tsbMax * 1.1, -30, p.status.critical, "Overreaching"),
            ],
          },
          markLine: {
            silent: true,
            symbol: "none",
            label: { show: false },
            lineStyle: { color: p.axis, type: "solid" },
            data: [{ yAxis: 0 }],
          },
        })
      } else if (lane.key === "load") {
        series.push({
          name: "Load",
          type: "bar",
          xAxisIndex: i,
          yAxisIndex: i,
          data: days.map((d) => d.load || null),
          barMaxWidth: 6,
          itemStyle: { color: p.sequential[3], borderRadius: [2, 2, 0, 0] },
        })
      } else {
        series.push({
          name: "ACWR",
          type: "line",
          xAxisIndex: i,
          yAxisIndex: i,
          data: days.map((d) => d.acwr ?? null),
          showSymbol: false,
          connectNulls: false,
          lineStyle: { width: 1.5, color: p.series[6] },
          itemStyle: { color: p.series[6] },
          markArea: {
            silent: true,
            data: [
              band(0.8, 1.3, p.status.good, "Sweet spot 0.8–1.3"),
              band(1.5, 2, p.status.critical, "Injury risk > 1.5"),
            ],
          },
        })
      }
      top += lane.h + GAP
    })

    const idx = lanes.map((_, i) => i)
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      title: titles,
      grid: grids,
      xAxis: xAxes,
      yAxis: yAxes,
      series,
      legend: {
        top: 0,
        right: RIGHT,
        icon: "roundRect",
        itemWidth: 12,
        itemHeight: 3,
        textStyle: { color: p.textSecondary, fontSize: 11 },
        data: ["Fitness (CTL)", "Fatigue (ATL)", "Form (TSB)"],
      },
      axisPointer: {
        link: [{ xAxisIndex: "all" }],
        lineStyle: { color: p.text, opacity: 0.5 },
      },
      tooltip: {
        trigger: "axis",
        ...tooltipStyle(p),
        confine: true,
        formatter: (params: Array<{ dataIndex: number }>) => {
          const d = days[params[0]?.dataIndex ?? -1]
          if (!d) return ""
          let html = tooltipHeader(fmtDate(d.date), p)
          html += tooltipRow(ctlC, fmtNum(d.ctl, 1), "fitness (CTL)", p)
          html += tooltipRow(atlC, fmtNum(d.atl, 1), "fatigue (ATL)", p)
          html += tooltipRow(
            p.text,
            `${fmtSigned(d.tsb, 1)} · ${formLabel(d.tsb)}`,
            "form (TSB)",
            p,
          )
          html += tooltipRow(p.sequential[3], fmtNum(d.load), "load", p)
          if (d.count)
            html += tooltipRow(
              p.axis,
              `${fmtKm(d.distance_m, 1)} km`,
              `${d.count} run${d.count > 1 ? "s" : ""}`,
              p,
            )
          if (d.acwr != null)
            html += tooltipRow(p.series[6], fmtNum(d.acwr, 2), "ACWR", p)
          return html
        },
      },
      dataZoom: compact
        ? []
        : [
            { type: "inside", xAxisIndex: idx },
            {
              type: "slider",
              xAxisIndex: idx,
              height: 22,
              bottom: 6,
              left: LEFT,
              right: RIGHT,
              borderColor: p.grid,
              textStyle: { color: p.textSecondary, fontSize: 10 },
              labelFormatter: (_: number, v: string) => fmtShortDate(v),
            },
          ],
    }
  }, [days, p, compact])

  const height = compact ? 258 : 170 + 110 + 80 + 90 + GAP * 4 + 78
  const events = useMemo(
    () =>
      onDayClick
        ? {
            click: (params: { dataIndex: number }) => {
              const d = days[params.dataIndex]
              if (d?.count) onDayClick(d.date)
            },
          }
        : undefined,
    [onDayClick, days],
  )
  return (
    <EChart
      option={option}
      style={{ height }}
      events={events}
      ariaLabel="Fitness, fatigue and form over time"
    />
  )
}
