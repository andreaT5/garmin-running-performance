/**
 * Chart palette (validated reference palette from the data-viz method).
 *
 * - Categorical slots are assigned in fixed order, never cycled.
 * - Sequential = one hue (blue), light->dark; in dark mode the ramp is
 *   re-stepped so higher magnitudes are brighter on the dark surface.
 * - Status colours are reserved for state and always paired with icon+label.
 */
import { useTheme } from "@/components/theme-provider"

export type MetricKey =
  | "pace"
  | "gap"
  | "hr"
  | "power"
  | "cadence"
  | "stride"
  | "elevation"
  | "grade"

export interface ChartPalette {
  mode: "light" | "dark"
  text: string
  textSecondary: string
  grid: string
  axis: string
  surface: string
  tooltipBg: string
  border: string
  laneFill: string
  series: string[]
  sequential: string[]
  zones: string[]
  diverging: { neg: string[]; mid: string; pos: string[] }
  status: { good: string; warning: string; serious: string; critical: string }
  metric: Record<MetricKey, string>
  compare: [string, string]
  workout: Record<string, string>
}

const LIGHT_SERIES = [
  "#257de0",
  "#f47230",
  "#00b894",
  "#f2a600",
  "#ee7fac",
  "#008a17",
  "#6a4ce2",
  "#ec4647",
]
const DARK_SERIES = [
  "#338ced",
  "#e76624",
  "#00a888",
  "#d28e05",
  "#e24d8b",
  "#0aac23",
  "#9887ef",
  "#eb6263",
]

const STATUS = {
  good: "#0aac23",
  warning: "#fbb315",
  serious: "#f18a59",
  critical: "#dc3c3d",
}

function build(mode: "light" | "dark"): ChartPalette {
  const s = mode === "light" ? LIGHT_SERIES : DARK_SERIES
  const light = mode === "light"
  return {
    mode,
    text: light ? "#191919" : "#efefef",
    textSecondary: light ? "#666666" : "#9c9c9c",
    grid: light ? "#e7e7e7" : "#303030",
    axis: light ? "#c2c2c2" : "#474747",
    surface: light ? "#ffffff" : "#191919",
    tooltipBg: light ? "rgba(255,255,255,0.97)" : "rgba(28,28,28,0.97)",
    border: light ? "rgba(11,11,11,0.10)" : "rgba(255,255,255,0.12)",
    laneFill: light ? "rgba(25,25,25,0.035)" : "rgba(239,239,239,0.045)",
    series: s,
    sequential: light
      ? [
          "#cce3fd",
          "#9dc8f7",
          "#6aabf1",
          "#338ced",
          "#2370cd",
          "#1757ac",
          "#0e3d7e",
        ]
      : [
          "#0f4a96",
          "#1757ac",
          "#2370cd",
          "#338ced",
          "#6aabf1",
          "#9dc8f7",
          "#cce3fd",
        ],
    zones: light
      ? ["#84b9f3", "#519ced", "#257de0", "#1b64be", "#0e3d7e"]
      : ["#1757ac", "#2370cd", "#338ced", "#6aabf1", "#b6d5f8"],
    diverging: {
      neg: ["#0f4a96", "#338ced", "#9dc8f7"],
      mid: light ? "#bdbdbd" : "#6b6b6b",
      pos: ["#f5b0b0", "#ec4647", "#a51f20"],
    },
    status: STATUS,
    metric: {
      pace: s[0],
      gap: s[4],
      hr: s[7],
      power: s[6],
      cadence: s[2],
      stride: s[1],
      elevation: light ? "#8a8a8a" : "#8c8c8c",
      grade: s[3],
    },
    compare: [s[0], s[1]],
    workout: {
      recovery: s[0],
      easy: s[1],
      long: s[2],
      tempo: s[3],
      intervals: s[4],
      race: s[5],
    },
  }
}

const PALETTES = { light: build("light"), dark: build("dark") }

export function useChartPalette(): ChartPalette {
  const { resolvedTheme } = useTheme()
  return PALETTES[resolvedTheme]
}

export const FONT_FAMILY =
  'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif'

/** Shared tooltip styling for ECharts. */
export function tooltipStyle(p: ChartPalette) {
  return {
    backgroundColor: p.tooltipBg,
    borderColor: p.border,
    borderWidth: 1,
    padding: [8, 10],
    textStyle: { color: p.text, fontFamily: FONT_FAMILY, fontSize: 12 },
    extraCssText:
      "border-radius:8px;box-shadow:0 8px 24px rgba(0,0,0,0.18);backdrop-filter:blur(6px);",
  }
}

export function axisStyle(p: ChartPalette) {
  return {
    axisLine: { lineStyle: { color: p.axis } },
    axisTick: { show: false },
    axisLabel: {
      color: p.textSecondary,
      fontSize: 11,
      fontFamily: FONT_FAMILY,
    },
    splitLine: { lineStyle: { color: p.grid, width: 1 } },
    nameTextStyle: { color: p.textSecondary, fontSize: 11 },
  }
}

/** Tooltip row: short colored stroke key, value strong, label secondary. */
export function tooltipRow(
  color: string,
  value: string,
  label: string,
  p: ChartPalette,
) {
  return `<div style="display:flex;align-items:center;gap:8px;line-height:20px">
<span style="display:inline-block;width:12px;height:2px;border-radius:1px;background:${color}"></span>
<span style="font-weight:600;font-variant-numeric:tabular-nums;color:${p.text}">${value}</span>
<span style="color:${p.textSecondary}">${label}</span></div>`
}

export function tooltipHeader(text: string, p: ChartPalette) {
  return `<div style="color:${p.textSecondary};font-size:11px;margin-bottom:4px;font-variant-numeric:tabular-nums">${text}</div>`
}

/** Escape text for safe interpolation inside tooltip HTML. */
export function esc(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
}
