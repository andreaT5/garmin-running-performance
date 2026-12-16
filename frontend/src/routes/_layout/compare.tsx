import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { ArrowLeftRight, GitCompareArrows } from "lucide-react"
import { useMemo, useState } from "react"

import {
  ActivitiesService,
  type ActivityDetail,
  type ActivityPublic,
} from "@/client"
import { Segmented } from "@/components/Common/Segmented"
import { CompareChart } from "@/components/Compare/CompareChart"
import { type MetricKey, useChartPalette } from "@/components/charts/palette"
import {
  availableChannels,
  CHANNEL_BY_KEY,
  CHANNELS,
} from "@/components/Telemetry/channels"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { activityQuery, streamsQuery } from "@/hooks/queries"
import {
  fmtDate,
  fmtDuration,
  fmtKm,
  fmtNum,
  fmtPace,
  fmtSigned,
  paceSeconds,
  TZ,
} from "@/lib/format"
import { cn } from "@/lib/utils"

interface Search {
  a?: string
  b?: string
}

export const Route = createFileRoute("/_layout/compare")({
  component: Compare,
  validateSearch: (s: Record<string, unknown>): Search => ({
    a: typeof s.a === "string" ? s.a : undefined,
    b: typeof s.b === "string" ? s.b : undefined,
  }),
  head: () => ({ meta: [{ title: "Compare - Running Performance" }] }),
})

function Compare() {
  const { a, b } = Route.useSearch()
  const navigate = useNavigate({ from: Route.fullPath })
  const palette = useChartPalette()

  const list = useQuery({
    queryKey: ["activities", "picker"],
    queryFn: async () =>
      (
        await ActivitiesService.readActivities({
          query: { limit: 500, tz: TZ },
        })
      ).data,
  })

  const set = (key: "a" | "b", id: string) =>
    navigate({ search: (s) => ({ ...s, [key]: id }) })

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Compare runs</h1>
        <p className="text-muted-foreground">
          Overlay two runs on the same distance axis — see exactly where you
          gained or lost time.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Picker
          label="A"
          color={palette.compare[0]}
          value={a}
          options={list.data?.data ?? []}
          onChange={(id) => set("a", id)}
        />
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Swap A and B"
          disabled={!a || !b}
          onClick={() => navigate({ search: { a: b, b: a } })}
        >
          <ArrowLeftRight className="size-4" />
        </Button>
        <Picker
          label="B"
          color={palette.compare[1]}
          value={b}
          options={list.data?.data ?? []}
          onChange={(id) => set("b", id)}
        />
      </div>
      {a && b ? (
        <Comparison idA={a} idB={b} />
      ) : (
        <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed py-16 text-center text-muted-foreground">
          <GitCompareArrows className="size-8" />
          Pick two activities to compare (tip: same route, different days).
        </div>
      )}
    </div>
  )
}

function Picker({
  label,
  color,
  value,
  options,
  onChange,
}: {
  label: string
  color: string
  value?: string
  options: ActivityPublic[]
  onChange: (id: string) => void
}) {
  return (
    <div className="flex items-center gap-2">
      <span
        className="flex size-7 items-center justify-center rounded-full text-xs font-bold text-white"
        style={{ background: color }}
      >
        {label}
      </span>
      <Select value={value ?? ""} onValueChange={onChange}>
        <SelectTrigger className="w-[300px]" aria-label={`Activity ${label}`}>
          <SelectValue placeholder="Select an activity" />
        </SelectTrigger>
        <SelectContent className="max-h-80">
          {options.map((o) => (
            <SelectItem key={o.id} value={o.id}>
              <span className="tabular-nums text-muted-foreground">
                {fmtDate(o.start_time)}
              </span>{" "}
              {o.name} · {fmtKm(o.distance_m, 1)} km
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  )
}

function Comparison({ idA, idB }: { idA: string; idB: string }) {
  const palette = useChartPalette()
  const actA = useQuery(activityQuery(idA))
  const actB = useQuery(activityQuery(idB))
  const sA = useQuery(streamsQuery(idA))
  const sB = useQuery(streamsQuery(idB))
  const [smoothing, setSmoothing] = useState(10)
  const available = useMemo(() => {
    if (!sA.data || !sB.data) return []
    const b = availableChannels(sB.data)
    return availableChannels(sA.data).filter((k) => b.includes(k))
  }, [sA.data, sB.data])
  const [picked, setPicked] = useState<MetricKey[]>([
    "pace",
    "hr",
    "cadence",
    "elevation",
  ])
  const channels = useMemo(
    () =>
      CHANNELS.map((c) => c.key).filter(
        (k) => available.includes(k) && picked.includes(k),
      ),
    [available, picked],
  )

  if (actA.isError || actB.isError)
    return <p className="text-muted-foreground">Activity not found.</p>
  if (!actA.data || !actB.data || !sA.data || !sB.data)
    return <Skeleton className="h-[600px]" />

  return (
    <div className="flex flex-col gap-6">
      <SummaryTable a={actA.data} b={actB.data} colors={palette.compare} />
      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-2">
          <CardTitle className="text-base">Telemetry overlay</CardTitle>
          <div className="flex flex-wrap items-center gap-2">
            <Segmented
              ariaLabel="Smoothing"
              value={String(smoothing)}
              onChange={(v) => setSmoothing(Number(v))}
              options={[
                { value: "1", label: "Raw" },
                { value: "5", label: "5 s" },
                { value: "10", label: "10 s" },
                { value: "30", label: "30 s" },
              ]}
            />
            {available.map((k) => {
              const on = picked.includes(k)
              return (
                <button
                  key={k}
                  type="button"
                  aria-pressed={on}
                  onClick={() =>
                    setPicked((p) =>
                      on ? p.filter((x) => x !== k) : [...p, k],
                    )
                  }
                  className={cn(
                    "rounded-full border px-2.5 py-1 text-xs",
                    on
                      ? "bg-accent text-foreground dark:bg-input/50"
                      : "text-muted-foreground",
                  )}
                >
                  {CHANNEL_BY_KEY[k].label}
                </button>
              )
            })}
          </div>
        </CardHeader>
        <CardContent>
          <CompareChart
            a={sA.data}
            b={sB.data}
            nameA={actA.data.name}
            nameB={actB.data.name}
            channels={channels}
            smoothing={smoothing}
            palette={palette}
          />
        </CardContent>
      </Card>
    </div>
  )
}

interface MetricRow {
  label: string
  a: number | null | undefined
  b: number | null | undefined
  fmt: (v: number | null | undefined) => string
  /** "lower" if a lower value is better */
  better?: "higher" | "lower"
  deltaFmt?: (d: number) => string
}

function SummaryTable({
  a,
  b,
  colors,
}: {
  a: ActivityDetail
  b: ActivityDetail
  colors: [string, string]
}) {
  const rows: MetricRow[] = [
    {
      label: "Distance",
      a: a.distance_m,
      b: b.distance_m,
      fmt: (v) => `${fmtKm(v)} km`,
      deltaFmt: (d) => `${fmtSigned(d / 1000, 2)} km`,
    },
    {
      label: "Moving time",
      a: a.moving_time_s,
      b: b.moving_time_s,
      fmt: fmtDuration,
      deltaFmt: (d) =>
        `${d > 0 ? "+" : d < 0 ? "−" : ""}${fmtDuration(Math.abs(d))}`,
    },
    {
      label: "Avg pace",
      a: paceSeconds(a.avg_speed_mps),
      b: paceSeconds(b.avg_speed_mps),
      fmt: (v) => (v ? fmtPace(1000 / v) : "--"),
      better: "lower",
      deltaFmt: (d) => `${fmtSigned(d)} s/km`,
    },
    {
      label: "GAP",
      a: paceSeconds(a.gap_speed_mps),
      b: paceSeconds(b.gap_speed_mps),
      fmt: (v) => (v ? fmtPace(1000 / v) : "--"),
      better: "lower",
      deltaFmt: (d) => `${fmtSigned(d)} s/km`,
    },
    {
      label: "Avg HR",
      a: a.avg_hr,
      b: b.avg_hr,
      fmt: (v) => `${fmtNum(v)} bpm`,
      better: "lower",
      deltaFmt: (d) => fmtSigned(d),
    },
    {
      label: "Efficiency",
      a: a.efficiency_factor,
      b: b.efficiency_factor,
      fmt: (v) => fmtNum(v, 2),
      better: "higher",
      deltaFmt: (d) => fmtSigned(d, 2),
    },
    {
      label: "Decoupling",
      a: a.decoupling_pct,
      b: b.decoupling_pct,
      fmt: (v) => `${fmtNum(v, 1)}%`,
      better: "lower",
      deltaFmt: (d) => fmtSigned(d, 1),
    },
    {
      label: "Cadence",
      a: a.avg_cadence_spm,
      b: b.avg_cadence_spm,
      fmt: (v) => `${fmtNum(v)} spm`,
      deltaFmt: (d) => fmtSigned(d),
    },
    {
      label: "Stride",
      a: a.avg_stride_m,
      b: b.avg_stride_m,
      fmt: (v) => `${fmtNum(v, 2)} m`,
      deltaFmt: (d) => fmtSigned(d, 2),
    },
    {
      label: "Power",
      a: a.avg_power_w,
      b: b.avg_power_w,
      fmt: (v) => `${fmtNum(v)} W`,
      deltaFmt: (d) => fmtSigned(d),
    },
    {
      label: "Elevation gain",
      a: a.elevation_gain_m,
      b: b.elevation_gain_m,
      fmt: (v) => `${fmtNum(v)} m`,
      deltaFmt: (d) => fmtSigned(d),
    },
    {
      label: "Training load",
      a: a.training_load,
      b: b.training_load,
      fmt: (v) => fmtNum(v),
      deltaFmt: (d) => fmtSigned(d),
    },
  ]
  return (
    <div className="overflow-x-auto rounded-lg border">
      <table className="w-full text-sm tabular-nums">
        <thead>
          <tr className="border-b text-left text-xs text-muted-foreground">
            <th className="px-3 py-2 font-medium">Metric</th>
            <th className="px-3 py-2 font-medium">
              <Link
                to="/activities/$activityId"
                params={{ activityId: a.id }}
                className="flex items-center gap-1.5 hover:underline"
              >
                <span
                  className="size-2 rounded-full"
                  style={{ background: colors[0] }}
                />
                A · {a.name}
                <span className="font-normal">({fmtDate(a.start_time)})</span>
              </Link>
            </th>
            <th className="px-3 py-2 font-medium">
              <Link
                to="/activities/$activityId"
                params={{ activityId: b.id }}
                className="flex items-center gap-1.5 hover:underline"
              >
                <span
                  className="size-2 rounded-full"
                  style={{ background: colors[1] }}
                />
                B · {b.name}
                <span className="font-normal">({fmtDate(b.start_time)})</span>
              </Link>
            </th>
            <th className="px-3 py-2 text-right font-medium">B − A</th>
          </tr>
        </thead>
        <tbody>
          {rows
            .filter((r) => r.a != null || r.b != null)
            .map((r) => {
              const d = r.a != null && r.b != null ? r.b - r.a : null
              const good =
                d == null || d === 0 || !r.better
                  ? null
                  : r.better === "higher"
                    ? d > 0
                    : d < 0
              return (
                <tr key={r.label} className="border-b last:border-0">
                  <td className="px-3 py-1.5 text-muted-foreground">
                    {r.label}
                  </td>
                  <td className="px-3 py-1.5">{r.fmt(r.a)}</td>
                  <td className="px-3 py-1.5">{r.fmt(r.b)}</td>
                  <td
                    className={cn(
                      "px-3 py-1.5 text-right",
                      good === true && "text-emerald-700 dark:text-emerald-400",
                      good === false && "text-amber-700 dark:text-amber-400",
                    )}
                  >
                    {d == null
                      ? "--"
                      : r.deltaFmt
                        ? r.deltaFmt(d)
                        : fmtSigned(d)}
                  </td>
                </tr>
              )
            })}
        </tbody>
      </table>
    </div>
  )
}
