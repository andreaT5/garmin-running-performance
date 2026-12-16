import type { EChartsCoreOption } from "echarts/core"
import { useMemo } from "react"

import type { ActivityStreams } from "@/client"
import { EChart } from "@/components/charts/EChart"
import {
  axisStyle,
  type ChartPalette,
  esc,
  FONT_FAMILY,
  type MetricKey,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"
import { CHANNEL_BY_KEY } from "@/components/Telemetry/channels"
import { fmtDuration, fmtSigned } from "@/lib/format"
import { nearestIndex, robustRange, timeDelta } from "@/lib/telemetry"

const LEFT = 60
const RIGHT = 16
const GAP = 14

interface Props {
  a: ActivityStreams
  b: ActivityStreams
  nameA: string
  nameB: string
  channels: MetricKey[]
  smoothing: number
  palette: ChartPalette
}

/**
 * Two runs overlaid on a shared distance axis. Top lane: time delta of B vs
 * A at equal distance (above zero = B behind). Below: one lane per channel,
 * A and B as two lines (fixed colours) — never a dual axis.
 */
export function CompareChart({
  a,
  b,
  nameA,
  nameB,
  channels,
  smoothing,
  palette: p,
}: Props) {
  const delta = useMemo(() => timeDelta(a, b, 10), [a, b])
  const valuesA = useMemo(
    () =>
      Object.fromEntries(
        channels.map((k) => [k, CHANNEL_BY_KEY[k].compute(a, smoothing)]),
      ),
    [a, channels, smoothing],
  )
  const valuesB = useMemo(
    () =>
      Object.fromEntries(
        channels.map((k) => [k, CHANNEL_BY_KEY[k].compute(b, smoothing)]),
      ),
    [b, channels, smoothing],
  )
  const xa = useMemo(() => a.distance_m.map((d) => d / 1000), [a])
  const xb = useMemo(() => b.distance_m.map((d) => d / 1000), [b])
  const maxX = Math.max(xa[xa.length - 1] ?? 0, xb[xb.length - 1] ?? 0)

  const lanes = useMemo(
    () => [
      { key: "delta" as const, height: 110 },
      ...channels.map((k) => ({ key: k, height: CHANNEL_BY_KEY[k].height })),
    ],
    [channels],
  )
  const height = lanes.reduce((h, l) => h + l.height + GAP, 0) + 70

  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const grids: object[] = []
    const xAxes: object[] = []
    const yAxes: object[] = []
    const titles: object[] = []
    const series: object[] = []
    let top = 10
    const [colA, colB] = p.compare

    lanes.forEach((lane, i) => {
      const isLast = i === lanes.length - 1
      grids.push({ left: LEFT, right: RIGHT, top, height: lane.height })
      xAxes.push({
        type: "value",
        gridIndex: i,
        min: 0,
        max: maxX,
        ...axis,
        axisLabel: {
          ...axis.axisLabel,
          show: isLast,
          formatter: (v: number) => `${v.toFixed(v < 10 ? 1 : 0)} km`,
        },
        axisLine: { show: isLast, lineStyle: { color: p.axis } },
        axisPointer: {
          label: {
            show: isLast,
            formatter: ({ value }: { value: number }) =>
              `${value.toFixed(2)} km`,
            backgroundColor: p.text,
            color: p.surface,
          },
        },
      })
      if (lane.key === "delta") {
        titles.push({
          text: `Δ time  {u|B vs A · above 0 = B behind}`,
          left: LEFT + 6,
          top: top + 2,
          textStyle: {
            fontSize: 11,
            fontWeight: 600,
            color: p.textSecondary,
            rich: {
              u: { fontSize: 10, fontWeight: 400, color: p.textSecondary },
            },
          },
        })
        const r = robustRange(delta.delta, 0, 1, 0.12) ?? [-1, 1]
        const m = Math.max(Math.abs(r[0]), Math.abs(r[1]), 5)
        yAxes.push({
          type: "value",
          gridIndex: i,
          min: -m,
          max: m,
          splitNumber: 4,
          ...axis,
          axisLine: { show: false },
          axisLabel: {
            ...axis.axisLabel,
            showMinLabel: false,
            showMaxLabel: false,
            formatter: (v: number) => `${fmtSigned(v)}s`,
          },
        })
        // Two clipped areas (behind / ahead) + the delta line on top
        const pts = delta.distance.map((d, k) => [d / 1000, delta.delta[k]])
        for (const [id, color, clip] of [
          ["delta-behind", p.diverging.pos[1], (v: number) => Math.max(v, 0)],
          ["delta-ahead", p.diverging.neg[1], (v: number) => Math.min(v, 0)],
        ] as const) {
          series.push({
            id,
            name: id === "delta-behind" ? "B behind" : "B ahead",
            type: "line",
            xAxisIndex: i,
            yAxisIndex: i,
            data: pts.map(([x, v]) => [x, clip(v)]),
            showSymbol: false,
            animation: false,
            silent: true,
            lineStyle: { width: 0 },
            itemStyle: { color },
            areaStyle: { origin: 0, color, opacity: 0.35 },
            tooltip: { show: false },
          })
        }
        series.push({
          id: "delta",
          name: "Δ time",
          type: "line",
          xAxisIndex: i,
          yAxisIndex: i,
          data: pts,
          showSymbol: false,
          animation: false,
          lineStyle: { width: 1.6, color: p.text },
          itemStyle: { color: p.text },
          markLine: {
            silent: true,
            symbol: "none",
            label: { show: false },
            lineStyle: { color: p.axis, type: "solid", width: 1 },
            data: [{ yAxis: 0 }],
          },
        })
      } else {
        const ch = CHANNEL_BY_KEY[lane.key]
        titles.push({
          text: `${ch.label}  {u|${ch.unit}}`,
          left: LEFT + 6,
          top: top + 2,
          textStyle: {
            fontSize: 11,
            fontWeight: 600,
            color: p.textSecondary,
            rich: {
              u: { fontSize: 10, fontWeight: 400, color: p.textSecondary },
            },
          },
        })
        const va = valuesA[lane.key] ?? []
        const vb = valuesB[lane.key] ?? []
        const r = robustRange([...va, ...vb], 0.01, 0.99, 0.1)
        yAxes.push({
          type: "value",
          gridIndex: i,
          inverse: ch.inverse,
          min: r?.[0],
          max: r?.[1],
          splitNumber: 3,
          ...axis,
          axisLine: { show: false },
          axisLabel: {
            ...axis.axisLabel,
            showMinLabel: false,
            showMaxLabel: false,
            formatter: (v: number) =>
              ch.axisFormat ? ch.axisFormat(v) : Math.round(v).toString(),
          },
        })
        for (const [id, xs, vs, color, name] of [
          ["a", xa, va, colA, nameA],
          ["b", xb, vb, colB, nameB],
        ] as const) {
          series.push({
            id: `${lane.key}-${id}`,
            name,
            type: "line",
            xAxisIndex: i,
            yAxisIndex: i,
            data: xs.map((x, k) => [x, vs[k] ?? null]),
            showSymbol: false,
            sampling: "lttb",
            animation: false,
            lineStyle: { width: 1.5, color },
            itemStyle: { color },
            emphasis: { disabled: true },
          })
        }
      }
      top += lane.height + GAP
    })

    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      title: titles,
      grid: grids,
      xAxis: xAxes,
      yAxis: yAxes,
      series,
      axisPointer: {
        link: [{ xAxisIndex: "all" }],
        lineStyle: { color: p.text, opacity: 0.6 },
      },
      tooltip: {
        trigger: "axis",
        ...tooltipStyle(p),
        confine: true,
        transitionDuration: 0,
        formatter: (params: Array<{ axisValue: number }>) => {
          const x = params[0]?.axisValue
          if (x == null) return ""
          const ia = nearestIndex(xa, x)
          const ib = nearestIndex(xb, x)
          const k = nearestIndex(delta.distance, x * 1000)
          const dt = delta.delta[k]
          let html = tooltipHeader(`${x.toFixed(2)} km`, p)
          if (
            dt != null &&
            x * 1000 <= (delta.distance[delta.distance.length - 1] ?? 0)
          ) {
            html += tooltipRow(
              dt >= 0 ? p.diverging.pos[1] : p.diverging.neg[1],
              `${fmtSigned(dt, 1)} s`,
              dt >= 0 ? "B behind" : "B ahead",
              p,
            )
          }
          html += tooltipRow(
            colA,
            fmtDuration(a.time_s[ia]),
            `A · ${esc(nameA)}`,
            p,
          )
          html += tooltipRow(
            colB,
            fmtDuration(b.time_s[ib]),
            `B · ${esc(nameB)}`,
            p,
          )
          for (const ch of channels) {
            const def = CHANNEL_BY_KEY[ch]
            const v1 = valuesA[ch]?.[ia]
            const v2 = valuesB[ch]?.[ib]
            html += `<div style="margin-top:4px;color:${p.textSecondary};font-size:11px">${def.label} ${def.unit}</div>`
            html += tooltipRow(colA, v1 == null ? "--" : def.format(v1), "A", p)
            html += tooltipRow(colB, v2 == null ? "--" : def.format(v2), "B", p)
          }
          return html
        },
      },
      dataZoom: [
        {
          type: "inside",
          xAxisIndex: lanes.map((_, i) => i),
          filterMode: "none",
        },
        {
          type: "slider",
          xAxisIndex: lanes.map((_, i) => i),
          filterMode: "none",
          height: 24,
          bottom: 8,
          left: LEFT,
          right: RIGHT,
          borderColor: p.grid,
          textStyle: { color: p.textSecondary, fontSize: 10 },
          labelFormatter: (v: number) => `${v.toFixed(2)} km`,
        },
      ],
    }
  }, [
    lanes,
    delta,
    valuesA,
    valuesB,
    xa,
    xb,
    channels,
    nameA,
    nameB,
    maxX,
    p,
    a,
    b,
  ])

  return (
    <EChart
      option={option}
      style={{ height }}
      ariaLabel="Comparison of two runs"
    />
  )
}
