import { BarChart, HeatmapChart, LineChart, ScatterChart } from "echarts/charts"
import {
  AxisPointerComponent,
  BrushComponent,
  CalendarComponent,
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  MarkLineComponent,
  MarkPointComponent,
  TitleComponent,
  ToolboxComponent,
  TooltipComponent,
  VisualMapComponent,
} from "echarts/components"
import type { ECharts, EChartsCoreOption } from "echarts/core"
import * as echarts from "echarts/core"
import { CanvasRenderer } from "echarts/renderers"
import { useEffect, useLayoutEffect, useRef } from "react"

import { cn } from "@/lib/utils"

echarts.use([
  LineChart,
  BarChart,
  ScatterChart,
  HeatmapChart,
  GridComponent,
  TooltipComponent,
  AxisPointerComponent,
  DataZoomComponent,
  MarkAreaComponent,
  MarkLineComponent,
  MarkPointComponent,
  LegendComponent,
  VisualMapComponent,
  CalendarComponent,
  TitleComponent,
  ToolboxComponent,
  BrushComponent,
  CanvasRenderer,
])

export type ChartEvents = Record<string, (params: any, chart: ECharts) => void>

interface EChartProps {
  option: EChartsCoreOption
  className?: string
  style?: React.CSSProperties
  /** Charts sharing a group get synchronised tooltips / axis pointers. */
  group?: string
  events?: ChartEvents
  notMerge?: boolean
  onReady?: (chart: ECharts) => void
  ariaLabel?: string
}

export function EChart({
  option,
  className,
  style,
  group,
  events,
  notMerge = true,
  onReady,
  ariaLabel,
}: EChartProps) {
  const ref = useRef<HTMLDivElement>(null)
  const chartRef = useRef<ECharts | null>(null)
  const eventsRef = useRef<ChartEvents | undefined>(events)
  eventsRef.current = events

  // biome-ignore lint/correctness/useExhaustiveDependencies: init once per mount
  useLayoutEffect(() => {
    if (!ref.current) return
    const chart = echarts.init(ref.current, undefined, { renderer: "canvas" })
    chartRef.current = chart
    const observer = new ResizeObserver(() => chart.resize())
    observer.observe(ref.current)
    onReady?.(chart)
    return () => {
      observer.disconnect()
      chart.dispose()
      chartRef.current = null
    }
  }, [])

  useEffect(() => {
    chartRef.current?.setOption(option, { notMerge, lazyUpdate: false })
  }, [option, notMerge])

  const eventNames = Object.keys(events ?? {}).join("|")
  // Handlers are read through eventsRef, so only rebind when the set of names changes
  useEffect(() => {
    const chart = chartRef.current
    if (!chart || !eventNames) return
    const names = eventNames.split("|")
    const handlers = names.map((name) => {
      const handler = (params: unknown) =>
        eventsRef.current?.[name]?.(params, chart)
      chart.on(name, handler)
      return [name, handler] as const
    })
    return () => {
      for (const [name, handler] of handlers) chart.off(name, handler)
    }
  }, [eventNames])

  useEffect(() => {
    const chart = chartRef.current
    if (!chart || !group) return
    chart.group = group
    echarts.connect(group)
  }, [group])

  return (
    <div
      ref={ref}
      role="img"
      aria-label={ariaLabel}
      className={cn("w-full", className)}
      style={style}
    />
  )
}

export { echarts }
