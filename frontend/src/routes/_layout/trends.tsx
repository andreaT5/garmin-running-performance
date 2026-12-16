import { useQuery } from "@tanstack/react-query"
import { createFileRoute, useNavigate } from "@tanstack/react-router"
import { useCallback, useMemo, useState } from "react"

import type { TrendBucket } from "@/client"
import { Segmented } from "@/components/Common/Segmented"
import { tooltipRow, useChartPalette } from "@/components/charts/palette"
import {
  ActivityScatter,
  POINT_METRICS,
  type PointMetric,
} from "@/components/Trends/ActivityScatter"
import { CalendarHeatmap } from "@/components/Trends/CalendarHeatmap"
import { FitnessChart } from "@/components/Trends/FitnessChart"
import { TrendChart, type TrendSeries } from "@/components/Trends/TrendChart"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import {
  fitnessQuery,
  overviewQuery,
  pointsQuery,
  trendsQuery,
} from "@/hooks/queries"
import {
  daysAgo,
  fmtDate,
  fmtHours,
  fmtMonth,
  fmtNum,
  fmtPaceSec,
  fmtShortDate,
  isoDate,
  WORKOUT_LABELS,
  WORKOUT_TYPES,
} from "@/lib/format"

type Range = "12w" | "6m" | "1y" | "2y" | "all"
const RANGE_DAYS: Record<Exclude<Range, "all">, number> = {
  "12w": 84,
  "6m": 182,
  "1y": 365,
  "2y": 730,
}

export const Route = createFileRoute("/_layout/trends")({
  component: TrendsPage,
  head: () => ({ meta: [{ title: "Trends - Running Performance" }] }),
})

function TrendsPage() {
  const palette = useChartPalette()
  const navigate = useNavigate()
  const [range, setRange] = useState<Range>("6m")
  const [bucketPref, setBucketPref] = useState<"week" | "month">("week")
  const [metric, setMetric] = useState<PointMetric>("efficiency_factor")
  const overview = useQuery(overviewQuery())

  const days = useMemo(() => {
    if (range !== "all") return RANGE_DAYS[range]
    const first = overview.data?.first_activity_date
    if (!first) return 365
    const diff =
      Math.ceil(
        (Date.now() - new Date(`${first}T00:00:00`).getTime()) / 86400000,
      ) + 7
    return Math.min(3650, Math.max(30, diff))
  }, [range, overview.data?.first_activity_date])
  const start = isoDate(daysAgo(days))
  const bucket = days > 400 ? "month" : bucketPref

  const trends = useQuery(trendsQuery(bucket, start))
  const fitness = useQuery(fitnessQuery(Math.max(days, 42)))
  const points = useQuery(pointsQuery(start))

  const openDay = useCallback(
    (date: string) => navigate({ to: "/activities", search: { day: date } }),
    [navigate],
  )

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Trends</h1>
          <p className="text-muted-foreground">
            Hover any chart: every panel follows the same {bucket}.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Segmented
            ariaLabel="Time range"
            value={range}
            onChange={setRange}
            options={[
              { value: "12w", label: "12W" },
              { value: "6m", label: "6M" },
              { value: "1y", label: "1Y" },
              { value: "2y", label: "2Y" },
              { value: "all", label: "All" },
            ]}
          />
          <Segmented
            ariaLabel="Bucket"
            value={bucket}
            onChange={setBucketPref}
            options={[
              { value: "week", label: "Weekly" },
              { value: "month", label: "Monthly" },
            ]}
          />
        </div>
      </div>

      {trends.data ? (
        <BucketCharts buckets={trends.data.buckets} bucket={bucket} />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="h-64" />
          ))}
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Fitness, fatigue & form</CardTitle>
          <CardDescription>
            Fitness = 42-day load average, fatigue = 7-day. Form (TSB) between
            −10 and −30 is productive training; above +5 you are fresh for a
            race. ACWR above 1.5 = ramping up too fast.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {fitness.data ? (
            <FitnessChart
              days={fitness.data.days.slice(-days)}
              palette={palette}
            />
          ) : (
            <Skeleton className="h-[540px]" />
          )}
        </CardContent>
      </Card>

      <div className="grid gap-4 xl:grid-cols-5">
        <Card className="xl:col-span-3">
          <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2">
            <div>
              <CardTitle>Every run</CardTitle>
              <CardDescription>{POINT_METRICS[metric].hint}</CardDescription>
            </div>
            <Segmented
              ariaLabel="Metric"
              value={metric}
              onChange={setMetric}
              options={(Object.keys(POINT_METRICS) as PointMetric[]).map(
                (k) => ({
                  value: k,
                  label: POINT_METRICS[k].label,
                }),
              )}
            />
          </CardHeader>
          <CardContent>
            {points.data ? (
              <ActivityScatter
                points={points.data.data}
                metric={metric}
                palette={palette}
              />
            ) : (
              <Skeleton className="h-80" />
            )}
          </CardContent>
        </Card>
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle>Consistency</CardTitle>
            <CardDescription>
              Daily distance over the last 12 months
            </CardDescription>
          </CardHeader>
          <CardContent>
            {fitness.data ? (
              <CalendarHeatmap
                days={fitness.data.days}
                palette={palette}
                onDayClick={openDay}
              />
            ) : (
              <Skeleton className="h-40" />
            )}
            {fitness.data && (
              <ConsistencyStats days={fitness.data.days.slice(-days)} />
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

function ConsistencyStats({
  days,
}: {
  days: { count: number; date: string }[]
}) {
  const active = days.filter((d) => d.count > 0).length
  let streak = 0
  let best = 0
  let weekStreak = 0
  // weeks with at least 3 runs, counted back from the current week
  const weeks: number[] = []
  for (let i = days.length - 1; i >= 0; i -= 7) {
    const w = days
      .slice(Math.max(0, i - 6), i + 1)
      .reduce((s, d) => s + (d.count > 0 ? 1 : 0), 0)
    weeks.push(w)
  }
  for (const w of weeks) {
    if (w >= 3) weekStreak++
    else break
  }
  for (const d of days) {
    streak = d.count > 0 ? streak + 1 : 0
    best = Math.max(best, streak)
  }
  return (
    <dl className="mt-4 grid grid-cols-3 gap-3 text-center">
      <div>
        <dt className="text-xs text-muted-foreground">Run days</dt>
        <dd className="text-lg font-semibold tabular-nums">
          {active}
          <span className="text-xs font-normal text-muted-foreground">
            {" "}
            / {days.length}
          </span>
        </dd>
      </div>
      <div>
        <dt className="text-xs text-muted-foreground">Longest streak</dt>
        <dd className="text-lg font-semibold tabular-nums">{best} d</dd>
      </div>
      <div>
        <dt className="text-xs text-muted-foreground">Weeks ≥ 3 runs</dt>
        <dd className="text-lg font-semibold tabular-nums">
          {weekStreak} in a row
        </dd>
      </div>
    </dl>
  )
}

function BucketCharts({
  buckets,
  bucket,
}: {
  buckets: TrendBucket[]
  bucket: "week" | "month"
}) {
  const p = useChartPalette()
  const labels = useMemo(() => buckets.map((b) => b.start), [buckets])
  const headerFor = useCallback(
    (i: number) => {
      const b = buckets[i]
      if (!b) return ""
      return bucket === "week"
        ? `Week of ${fmtDate(b.start)} · ${b.count} run${b.count === 1 ? "" : "s"}`
        : `${fmtMonth(b.start)} · ${b.count} run${b.count === 1 ? "" : "s"}`
    },
    [buckets, bucket],
  )
  const axisLabel = useCallback(
    (v: string) => (bucket === "week" ? fmtShortDate(v) : fmtMonth(v)),
    [bucket],
  )

  const charts = useMemo(() => {
    const types = WORKOUT_TYPES.filter((t) =>
      buckets.some((b) => (b.distance_by_type[t] ?? 0) > 0),
    )
    const volume: TrendSeries[] = types.map((t) => ({
      name: WORKOUT_LABELS[t],
      color: p.workout[t],
      type: "bar",
      stack: "vol",
      values: buckets.map((b) =>
        b.distance_by_type[t] ? b.distance_by_type[t] / 1000 : null,
      ),
    }))
    const zoneSeries: TrendSeries[] = [0, 1, 2, 3, 4].map((z) => ({
      name: `Z${z + 1}`,
      color: p.zones[z],
      type: "bar",
      stack: "z",
      values: buckets.map((b) => {
        const tot = b.hr_zones_s.reduce((s, v) => s + v, 0)
        return tot ? ((b.hr_zones_s[z] ?? 0) / tot) * 100 : null
      }),
    }))
    const pace = (v?: number | null) => (v ? 1000 / v : null)
    return { volume, zoneSeries, pace }
  }, [buckets, p])

  const g = "trends"
  const common = { labels, headerFor, axisLabel, palette: p, group: g }
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <ChartCard title="Volume by workout type" subtitle="km">
        <TrendChart
          {...common}
          series={charts.volume}
          format={(v) => `${v.toFixed(1)} km`}
          axisFormat={(v) => `${v}`}
          extra={(i) => {
            const b = buckets[i]
            const total = b ? (b.distance_m / 1000).toFixed(1) : "0"
            return tooltipRow(
              p.text,
              `${total} km`,
              `total · ${fmtHours(b?.moving_time_s)}`,
              p,
            )
          }}
        />
      </ChartCard>
      <ChartCard title="Training load" subtitle="sum of per-run load">
        <TrendChart
          {...common}
          series={[
            {
              name: "Load",
              color: p.sequential[3],
              type: "bar",
              values: buckets.map((b) => b.training_load || null),
            },
          ]}
          format={(v) => fmtNum(v)}
        />
      </ChartCard>
      <ChartCard
        title="Pace & grade-adjusted pace"
        subtitle="min/km · faster is up"
      >
        <TrendChart
          {...common}
          inverse
          series={[
            {
              name: "Avg pace",
              color: p.metric.pace,
              values: buckets.map((b) => charts.pace(b.avg_speed_mps)),
            },
            {
              name: "GAP",
              color: p.metric.gap,
              dashed: true,
              values: buckets.map((b) => charts.pace(b.gap_speed_mps)),
            },
          ]}
          format={(v) => fmtPaceSec(v)}
        />
      </ChartCard>
      <ChartCard
        title="Aerobic efficiency"
        subtitle="GAP m/min per beat · higher is fitter"
      >
        <TrendChart
          {...common}
          series={[
            {
              name: "Efficiency factor",
              color: p.series[2],
              area: true,
              values: buckets.map((b) => b.efficiency_factor ?? null),
            },
          ]}
          format={(v) => v.toFixed(2)}
        />
      </ChartCard>
      <ChartCard title="Heart rate" subtitle="time-weighted average, bpm">
        <TrendChart
          {...common}
          series={[
            {
              name: "Avg HR",
              color: p.metric.hr,
              values: buckets.map((b) => b.avg_hr ?? null),
            },
          ]}
          format={(v) => fmtNum(v)}
        />
      </ChartCard>
      <ChartCard
        title="Intensity distribution"
        subtitle="% of time in each HR zone"
      >
        <TrendChart
          {...common}
          percent
          series={charts.zoneSeries}
          format={(v) => `${v.toFixed(0)}%`}
        />
      </ChartCard>
      <ChartCard title="Cadence" subtitle="steps/min">
        <TrendChart
          {...common}
          series={[
            {
              name: "Cadence",
              color: p.metric.cadence,
              values: buckets.map((b) => b.avg_cadence_spm ?? null),
            },
          ]}
          format={(v) => fmtNum(v)}
        />
      </ChartCard>
      <ChartCard title="Stride length" subtitle="m">
        <TrendChart
          {...common}
          series={[
            {
              name: "Stride",
              color: p.metric.stride,
              values: buckets.map((b) => b.avg_stride_m ?? null),
            },
          ]}
          format={(v) => v.toFixed(2)}
        />
      </ChartCard>
      <ChartCard title="Longest run" subtitle="km">
        <TrendChart
          {...common}
          series={[
            {
              name: "Longest",
              color: p.series[2],
              type: "bar",
              values: buckets.map((b) =>
                b.longest_m ? b.longest_m / 1000 : null,
              ),
            },
          ]}
          format={(v) => `${v.toFixed(1)} km`}
          axisFormat={(v) => `${v}`}
        />
      </ChartCard>
      <ChartCard title="VO₂max estimate" subtitle="ml/kg/min">
        <TrendChart
          {...common}
          series={[
            {
              name: "VO₂max",
              color: p.series[6],
              values: buckets.map((b) => b.vo2max ?? null),
            },
          ]}
          format={(v) => v.toFixed(1)}
        />
      </ChartCard>
    </div>
  )
}

function ChartCard({
  title,
  subtitle,
  children,
}: {
  title: string
  subtitle?: string
  children: React.ReactNode
}) {
  return (
    <Card className="gap-2 py-4">
      <CardHeader className="px-4">
        <CardTitle className="text-sm">
          {title}
          {subtitle && (
            <span className="ml-2 text-xs font-normal text-muted-foreground">
              {subtitle}
            </span>
          )}
        </CardTitle>
      </CardHeader>
      <CardContent className="px-2">{children}</CardContent>
    </Card>
  )
}
