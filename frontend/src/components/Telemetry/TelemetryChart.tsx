import type { ECharts, EChartsCoreOption } from "echarts/core"
import { useCallback, useEffect, useMemo, useRef } from "react"

import type { ActivityStreams, LapPublic } from "@/client"
import { EChart } from "@/components/charts/EChart"
import {
  axisStyle,
  type ChartPalette,
  FONT_FAMILY,
  type MetricKey,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"
import { fmtDuration } from "@/lib/format"
import { type Num, nearestIndex, robustRange } from "@/lib/telemetry"
import { CHANNEL_BY_KEY } from "./channels"
import { useTelemetryStore } from "./store"

export type XMode = "distance" | "time"

interface Props {
  streams: ActivityStreams
  laps: LapPublic[]
  channels: MetricKey[]
  values: Partial<Record<MetricKey, Num[]>>
  xMode: XMode
  selectMode: boolean
  palette: ChartPalette
}

const GRID_GAP = 14
const LEFT = 60
const RIGHT = 16
const SLIDER_H = 30

export function xValues(s: ActivityStreams, mode: XMode): number[] {
  return mode === "distance" ? s.distance_m.map((d) => d / 1000) : s.time_s
}

export function fmtX(v: number, mode: XMode): string {
  return mode === "distance" ? `${v.toFixed(2)} km` : fmtDuration(v)
}

/** Channels that get their own lane (GAP overlays pace when both are on). */
export function laneKeys(channels: MetricKey[]): MetricKey[] {
  return channels.filter((k) => !(k === "gap" && channels.includes("pace")))
}

export function chartHeight(channels: MetricKey[]): number {
  const lanes = laneKeys(channels)
  const body = lanes.reduce(
    (h, k) => h + CHANNEL_BY_KEY[k].height + GRID_GAP,
    0,
  )
  return body + 28 + SLIDER_H + 16
}

export function TelemetryChart({
  streams,
  laps,
  channels,
  values,
  xMode,
  selectMode,
  palette: p,
}: Props) {
  const store = useTelemetryStore()
  const chartRef = useRef<ECharts | null>(null)
  const xs = useMemo(() => xValues(streams, xMode), [streams, xMode])
  const lanes = useMemo(() => laneKeys(channels), [channels])
  const height = chartHeight(channels)

  const option = useMemo<EChartsCoreOption>(() => {
    const axis = axisStyle(p)
    const n = xs.length
    const grids: object[] = []
    const xAxes: object[] = []
    const yAxes: object[] = []
    const titles: object[] = []
    const series: object[] = []
    let top = 10

    const lapX = (offset: number) => xs[nearestIndex(streams.time_s, offset)]
    const lapAreas = laps.map((lap, k) => [
      {
        xAxis: lapX(lap.start_offset_s),
        itemStyle: { color: k % 2 === 1 ? p.laneFill : "rgba(0,0,0,0)" },
      },
      { xAxis: lapX(lap.end_offset_s) },
    ])
    const lapLines = laps
      .slice(1)
      .map((lap) => ({ xAxis: lapX(lap.start_offset_s) }))

    lanes.forEach((key, i) => {
      const ch = CHANNEL_BY_KEY[key]
      const isLast = i === lanes.length - 1
      grids.push({ left: LEFT, right: RIGHT, top, height: ch.height })
      titles.push({
        text: `${ch.label}  {u|${ch.unit}}`,
        left: LEFT + 6,
        top: top + 2,
        textStyle: {
          fontSize: 11,
          fontWeight: 600,
          color: p.textSecondary,
          fontFamily: FONT_FAMILY,
          rich: {
            u: { fontSize: 10, fontWeight: 400, color: p.textSecondary },
          },
        },
      })
      xAxes.push({
        type: "value",
        gridIndex: i,
        min: xs[0],
        max: xs[n - 1],
        ...axis,
        axisLabel: {
          ...axis.axisLabel,
          show: isLast,
          formatter: (v: number) =>
            xMode === "distance"
              ? `${v.toFixed(v < 10 ? 1 : 0)} km`
              : fmtDuration(v),
        },
        splitLine: { show: true, lineStyle: { color: p.grid } },
        axisLine: { show: isLast, lineStyle: { color: p.axis } },
        axisPointer: {
          label: {
            show: isLast,
            formatter: ({ value }: { value: number }) => fmtX(value, xMode),
            backgroundColor: p.text,
            color: p.surface,
            fontSize: 11,
          },
        },
      })

      const laneSeries: MetricKey[] =
        key === "pace" && channels.includes("gap") ? ["pace", "gap"] : [key]
      const allValues = laneSeries.flatMap((k) => values[k] ?? [])
      const range = robustRange(
        allValues,
        key === "elevation" ? 0 : 0.01,
        key === "elevation" ? 1 : 0.99,
        0.1,
      )
      yAxes.push({
        type: "value",
        gridIndex: i,
        inverse: ch.inverse,
        min: range ? range[0] : undefined,
        max: range ? range[1] : undefined,
        splitNumber: 3,
        scale: true,
        ...axis,
        axisLine: { show: false },
        axisLabel: {
          ...axis.axisLabel,
          showMinLabel: false,
          showMaxLabel: false,
          formatter: (v: number) =>
            ch.axisFormat ? ch.axisFormat(v) : Math.round(v).toString(),
        },
        axisPointer: { show: false },
      })

      laneSeries.forEach((k, j) => {
        const def = CHANNEL_BY_KEY[k]
        const ys = values[k] ?? []
        const color = p.metric[k]
        series.push({
          id: k,
          name: def.label,
          type: "line",
          xAxisIndex: i,
          yAxisIndex: i,
          data: xs.map((x, idx) => [x, ys[idx] ?? null]),
          showSymbol: false,
          symbol: "none",
          sampling: "lttb",
          connectNulls: false,
          animation: false,
          z: j === 0 ? 3 : 2,
          lineStyle: {
            width: j === 0 ? 1.6 : 1.2,
            color,
            type: j === 0 ? "solid" : [4, 3],
            opacity: j === 0 ? 1 : 0.9,
          },
          itemStyle: { color },
          emphasis: { disabled: true },
          areaStyle: def.area
            ? {
                color: {
                  type: "linear",
                  x: 0,
                  y: 0,
                  x2: 0,
                  y2: 1,
                  colorStops: [
                    { offset: 0, color: `${color}55` },
                    { offset: 1, color: `${color}08` },
                  ],
                },
                origin: k === "grade" ? 0 : "start",
              }
            : undefined,
          ...(j === 0
            ? {
                markArea: { silent: true, data: lapAreas },
                markLine: {
                  silent: true,
                  symbol: "none",
                  label: { show: false },
                  lineStyle: { color: p.axis, width: 1, type: "dotted" },
                  data: lapLines,
                },
              }
            : {}),
        })
      })
      top += ch.height + GRID_GAP
    })

    const axisIdx = lanes.map((_, i) => i)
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
        lineStyle: { color: p.text, width: 1, opacity: 0.6 },
      },
      tooltip: {
        trigger: "axis",
        ...tooltipStyle(p),
        axisPointer: { type: "line", animation: false },
        confine: true,
        transitionDuration: 0,
        formatter: (
          params: Array<{
            seriesId: string
            value: [number, number | null]
            dataIndex: number
          }>,
        ) => {
          if (!params.length) return ""
          const idx = nearestIndex(xs, params[0].value[0])
          const lapNo = laps.findIndex(
            (l) =>
              streams.time_s[idx] >= l.start_offset_s &&
              streams.time_s[idx] <= l.end_offset_s,
          )
          const head = `${(streams.distance_m[idx] / 1000).toFixed(2)} km · ${fmtDuration(streams.time_s[idx])}${
            lapNo >= 0 ? ` · Lap ${lapNo + 1}` : ""
          }`
          const rows = channels
            .map((k) => {
              const v = values[k]?.[idx]
              const def = CHANNEL_BY_KEY[k]
              return tooltipRow(
                p.metric[k],
                v == null ? "--" : `${def.format(v)}`,
                `${def.label} ${def.unit}`,
                p,
              )
            })
            .join("")
          return tooltipHeader(head, p) + rows
        },
      },
      // The select-to-zoom controller only exists while the toolbox is
      // rendered, so keep it mounted but invisible (controlled from React).
      toolbox: {
        show: true,
        right: -100,
        top: -100,
        itemSize: 0,
        feature: {
          dataZoom: {
            xAxisIndex: axisIdx,
            yAxisIndex: false,
            iconStyle: { opacity: 0 },
            brushStyle: {
              color:
                p.mode === "dark"
                  ? "rgba(51,140,237,0.18)"
                  : "rgba(37,125,224,0.14)",
              borderColor: p.metric.pace,
              borderWidth: 1,
            },
          },
        },
      },
      dataZoom: [
        {
          type: "inside",
          xAxisIndex: axisIdx,
          filterMode: "none",
          zoomOnMouseWheel: true,
          moveOnMouseMove: !selectMode,
          moveOnMouseWheel: false,
          minValueSpan: xMode === "distance" ? 0.05 : 15,
        },
        {
          type: "slider",
          xAxisIndex: axisIdx,
          filterMode: "none",
          height: SLIDER_H,
          bottom: 8,
          left: LEFT,
          right: RIGHT,
          borderColor: p.grid,
          fillerColor:
            p.mode === "dark"
              ? "rgba(51,140,237,0.18)"
              : "rgba(37,125,224,0.14)",
          handleStyle: { color: p.surface, borderColor: p.axis },
          moveHandleStyle: { color: p.axis },
          dataBackground: {
            lineStyle: { color: p.axis, opacity: 0.8 },
            areaStyle: { color: p.axis, opacity: 0.25 },
          },
          selectedDataBackground: {
            lineStyle: { color: p.metric.pace },
            areaStyle: { color: p.metric.pace, opacity: 0.2 },
          },
          textStyle: { color: p.textSecondary, fontSize: 10 },
          labelFormatter: (v: number) => fmtX(v, xMode),
          showDetail: true,
        },
      ],
    }
  }, [xs, lanes, channels, values, laps, streams, xMode, selectMode, p])

  // Activate drag-to-select zoom ("sector selection") after every option update
  // biome-ignore lint/correctness/useExhaustiveDependencies: setOption resets the global cursor
  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    chart.dispatchAction({
      type: "takeGlobalCursor",
      key: "dataZoomSelect",
      dataZoomSelectActive: selectMode,
    })
  }, [option, selectMode])

  // External cursor (map hover) -> move the axis pointer. With value axes
  // showTip needs a pixel position, so convert the sample's x into pixels.
  const firstLaneMid =
    10 + (lanes[0] ? CHANNEL_BY_KEY[lanes[0]].height / 2 : 40)
  useEffect(() => {
    return store.subscribe(() => {
      const chart = chartRef.current
      if (!chart || store.source === "chart") return
      if (store.index == null) {
        chart.dispatchAction({ type: "hideTip" })
        chart.dispatchAction({
          type: "updateAxisPointer",
          currTrigger: "leave",
        })
        return
      }
      const x = chart.convertToPixel({ xAxisIndex: 0 }, xs[store.index])
      if (x == null || !Number.isFinite(x)) return
      chart.dispatchAction({ type: "showTip", x, y: firstLaneMid })
    })
  }, [store, xs, firstLaneMid])

  // Programmatic zoom requests (lap / split / reset)
  useEffect(() => {
    return store.onZoomRequest((range) => {
      const chart = chartRef.current
      if (!chart) return
      if (!range) {
        chart.dispatchAction({ type: "dataZoom", start: 0, end: 100 })
        store.setRange(null)
        return
      }
      chart.dispatchAction({
        type: "dataZoom",
        startValue: xs[range[0]],
        endValue: xs[range[1]],
      })
      store.setRange(range)
    })
  }, [store, xs])

  // Keep the selected range when switching distance/time axes
  useEffect(() => {
    const r = store.range
    const chart = chartRef.current
    if (r && chart) {
      chart.dispatchAction({
        type: "dataZoom",
        startValue: xs[r[0]],
        endValue: xs[r[1]],
      })
    }
  }, [xs, store])

  const onZoom = useCallback(
    (_: unknown, chart: ECharts) => {
      const opt = chart.getOption() as {
        dataZoom?: Array<{ start: number; end: number }>
      }
      const dz = opt.dataZoom?.[0]
      if (!dz) return
      if (dz.start <= 0.01 && dz.end >= 99.99) {
        store.setRange(null)
        return
      }
      const x0 = xs[0]
      const x1 = xs[xs.length - 1]
      const v0 = x0 + ((x1 - x0) * dz.start) / 100
      const v1 = x0 + ((x1 - x0) * dz.end) / 100
      store.setRange([nearestIndex(xs, v0), nearestIndex(xs, v1)])
    },
    [store, xs],
  )

  const events = useMemo(
    () => ({
      updateAxisPointer: (params: { axesInfo?: Array<{ value: number }> }) => {
        const info = params.axesInfo?.[0]
        if (!info) return
        store.setIndex(nearestIndex(xs, info.value), "chart")
      },
      globalout: () => store.setIndex(null, "chart"),
      datazoom: onZoom,
    }),
    [store, xs, onZoom],
  )

  return (
    <EChart
      option={option}
      style={{ height }}
      events={events}
      onReady={(c) => {
        chartRef.current = c
      }}
      ariaLabel="Stacked telemetry channels with a shared distance/time axis"
    />
  )
}
