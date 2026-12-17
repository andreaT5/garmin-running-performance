import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import {
  ArrowRight,
  Footprints,
  HeartPulse,
  Settings2,
  Upload,
} from "lucide-react"
import { useCallback, useMemo } from "react"

import { ActivitiesService, type ThresholdValue } from "@/client"
import { UploadDialog } from "@/components/Activity/UploadDialog"
import { InsightsList } from "@/components/Common/InsightsList"
import { RouteThumb } from "@/components/Common/RouteThumb"
import { StatTile } from "@/components/Common/StatTile"
import { WorkoutBadge } from "@/components/Common/WorkoutBadge"
import { useChartPalette } from "@/components/charts/palette"
import { GoalBar, GoalStatus } from "@/components/Goals/GoalCard"
import { fmtGoalValue } from "@/components/Goals/goalFormat"
import { FitnessChart, formLabel } from "@/components/Trends/FitnessChart"
import { TrendChart } from "@/components/Trends/TrendChart"
import { Button } from "@/components/ui/button"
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
  goalsQuery,
  overviewQuery,
  trendsQuery,
} from "@/hooks/queries"
import useAuth from "@/hooks/useAuth"
import {
  daysAgo,
  fmtDate,
  fmtDuration,
  fmtHours,
  fmtKm,
  fmtNum,
  fmtPace,
  fmtShortDate,
  fmtSigned,
  isoDate,
  TZ,
} from "@/lib/format"

export const Route = createFileRoute("/_layout/")({
  component: Dashboard,
  head: () => ({ meta: [{ title: "Dashboard - Running Performance" }] }),
})

function Dashboard() {
  const { user } = useAuth()
  const palette = useChartPalette()
  const overview = useQuery(overviewQuery())
  const fitness = useQuery(fitnessQuery(120))
  const weekly = useQuery(trendsQuery("week", isoDate(daysAgo(7 * 15))))
  const goals = useQuery(goalsQuery())
  const recent = useQuery({
    queryKey: ["activities", "recent"],
    queryFn: async () =>
      (await ActivitiesService.readActivities({ query: { limit: 6, tz: TZ } }))
        .data,
  })

  const o = overview.data
  const weeks = weekly.data?.buckets ?? []
  const labels = useMemo(() => weeks.map((b) => b.start), [weeks])
  const headerFor = useCallback(
    (i: number) =>
      weeks[i]
        ? `Week of ${fmtDate(weeks[i].start)} · ${weeks[i].count} runs`
        : "",
    [weeks],
  )

  if (overview.isLoading || !o) {
    return (
      <div className="flex flex-col gap-6">
        <Skeleton className="h-10 w-72" />
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="h-24" />
          ))}
        </div>
        <Skeleton className="h-72" />
      </div>
    )
  }

  const firstName = user?.full_name?.split(" ")[0] || user?.email?.split("@")[0]
  if (!o.all_time.count) return <Onboarding name={firstName} />

  const tw = o.this_week
  const lw = o.last_week
  const f = o.fitness
  const pmcDays = fitness.data?.days.slice(-90) ?? []

  return (
    <div className="flex flex-col gap-6" data-testid="dashboard">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">
            Hi, {firstName} 👋
          </h1>
          <p className="text-muted-foreground">
            {o.all_time.count} runs · {fmtKm(o.all_time.distance_m, 0)} km
            logged since {fmtDate(o.first_activity_date)}
          </p>
        </div>
        <UploadDialog />
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <StatTile
          label="This week"
          value={fmtKm(tw.distance_m, 1)}
          unit="km"
          goodWhen="neutral"
          delta={(tw.distance_m ?? 0) - (lw.distance_m ?? 0)}
          deltaLabel={`${fmtSigned(((tw.distance_m ?? 0) - (lw.distance_m ?? 0)) / 1000, 1)} km vs last week`}
          hint={`${tw.count} runs · ${fmtHours(tw.moving_time_s)} · +${fmtNum(tw.elevation_gain_m)} m`}
        />
        <StatTile
          label="Weekly load"
          value={fmtNum(tw.training_load)}
          goodWhen="neutral"
          delta={(tw.training_load ?? 0) - (lw.training_load ?? 0)}
          deltaLabel={`${fmtSigned((tw.training_load ?? 0) - (lw.training_load ?? 0))} vs last week`}
          hint="Sum of per-run training load this week"
        />
        <StatTile
          label="Fitness (CTL)"
          value={fmtNum(f.ctl, 1)}
          accent={palette.series[0]}
          delta={f.ramp_rate}
          deltaLabel={
            f.ramp_rate != null
              ? `${fmtSigned(f.ramp_rate, 1)} / week`
              : undefined
          }
          hint="42-day weighted training load. Ramp rate above ~8/week raises injury risk."
        />
        <StatTile
          label="Form (TSB)"
          value={fmtSigned(f.tsb, 1)}
          hint={`Fatigue (ATL) ${fmtNum(f.atl, 1)}. −10 to −30 = productive training, > +5 = fresh.`}
        >
          <span className="text-xs text-muted-foreground">
            {formLabel(f.tsb)}
          </span>
        </StatTile>
        <StatTile
          label="ACWR"
          value={fmtNum(f.acwr, 2)}
          hint="Acute:chronic workload ratio (7 vs 28 days). Sweet spot 0.8–1.3; above 1.5 = spike."
        >
          <span className="text-xs text-muted-foreground">
            {f.acwr == null
              ? "Needs 3+ weeks"
              : f.acwr > 1.5
                ? "Spike — ease off"
                : f.acwr >= 0.8 && f.acwr <= 1.3
                  ? "Sweet spot"
                  : f.acwr < 0.8
                    ? "Detraining zone"
                    : "Elevated"}
          </span>
        </StatTile>
        <StatTile
          label="VO₂max est."
          value={fmtNum(o.vo2max, 1)}
          delta={o.vo2max_delta_30d}
          deltaLabel={
            o.vo2max_delta_30d != null
              ? `${fmtSigned(o.vo2max_delta_30d, 1)} in 30 days`
              : undefined
          }
          hint={o.vdot ? `VDOT ${fmtNum(o.vdot, 1)}` : undefined}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="gap-2">
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle className="text-base">Weekly volume</CardTitle>
              <CardDescription>Last 15 weeks, km</CardDescription>
            </div>
            <Button asChild variant="ghost" size="sm">
              <Link to="/trends">
                Trends <ArrowRight className="size-3.5" />
              </Link>
            </Button>
          </CardHeader>
          <CardContent className="px-2">
            {weeks.length ? (
              <TrendChart
                labels={labels}
                headerFor={headerFor}
                axisLabel={(v) => fmtShortDate(v)}
                series={[
                  {
                    name: "Distance",
                    color: palette.series[0],
                    type: "bar",
                    values: weeks.map((b) =>
                      b.distance_m ? b.distance_m / 1000 : null,
                    ),
                  },
                ]}
                format={(v) => `${v.toFixed(1)} km`}
                axisFormat={(v) => `${v}`}
                palette={palette}
                height={230}
              />
            ) : (
              <Skeleton className="h-56" />
            )}
          </CardContent>
        </Card>
        <Card className="gap-2">
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle className="text-base">Fitness & form</CardTitle>
              <CardDescription>Last 90 days</CardDescription>
            </div>
            <Button asChild variant="ghost" size="sm">
              <Link to="/trends">
                Details <ArrowRight className="size-3.5" />
              </Link>
            </Button>
          </CardHeader>
          <CardContent className="px-2">
            {pmcDays.length ? (
              <FitnessChart days={pmcDays} palette={palette} compact />
            ) : (
              <Skeleton className="h-56" />
            )}
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <section className="flex flex-col gap-3 xl:col-span-2">
          <h2 className="text-lg font-semibold">Coaching</h2>
          <InsightsList insights={o.insights} />
        </section>
        <div className="flex flex-col gap-4">
          <Card className="gap-3">
            <CardHeader className="flex flex-row items-center justify-between">
              <CardTitle className="text-base">Goals</CardTitle>
              <Button asChild variant="ghost" size="sm">
                <Link to="/goals">
                  Manage <ArrowRight className="size-3.5" />
                </Link>
              </Button>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              {goals.data?.data.filter((g) => g.is_active).length ? (
                goals.data.data
                  .filter((g) => g.is_active)
                  .slice(0, 4)
                  .map((g) => (
                    <div key={g.id} className="flex flex-col gap-1.5">
                      <div className="flex items-center justify-between gap-2 text-sm">
                        <span className="truncate font-medium">{g.title}</span>
                        <GoalStatus status={g.progress.status} />
                      </div>
                      <GoalBar goal={g} />
                      <span className="text-xs text-muted-foreground tabular-nums">
                        {fmtGoalValue(g.goal_type, g.progress.current_value)} /{" "}
                        {fmtGoalValue(g.goal_type, g.progress.target_value)} ·{" "}
                        {g.progress.days_left} days left
                      </span>
                    </div>
                  ))
              ) : (
                <p className="text-sm text-muted-foreground">
                  No active goals.{" "}
                  <Link to="/goals" className="underline underline-offset-2">
                    Set one
                  </Link>
                </p>
              )}
            </CardContent>
          </Card>
          <ThresholdsCard thresholds={o.thresholds} />
        </div>
      </div>

      <Card className="gap-2">
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle className="text-base">Recent runs</CardTitle>
          <Button asChild variant="ghost" size="sm">
            <Link to="/activities">
              All activities <ArrowRight className="size-3.5" />
            </Link>
          </Button>
        </CardHeader>
        <CardContent>
          <ul className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
            {recent.data?.data.map((a) => (
              <li key={a.id}>
                <Link
                  to="/activities/$activityId"
                  params={{ activityId: a.id }}
                  className="flex items-center gap-3 rounded-lg border p-3 transition-colors hover:bg-accent/50"
                >
                  <RouteThumb
                    points={a.route_preview}
                    size={44}
                    color={palette.workout[a.workout_type ?? "easy"]}
                  />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{a.name}</p>
                    <p className="text-xs text-muted-foreground tabular-nums">
                      {fmtDate(a.start_time)} · {fmtKm(a.distance_m)} km ·{" "}
                      {fmtDuration(a.moving_time_s)} ·{" "}
                      {fmtPace(a.avg_speed_mps)}
                    </p>
                  </div>
                  <WorkoutBadge type={a.workout_type ?? "easy"} />
                </Link>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  )
}

const SOURCE_LABEL: Record<ThresholdValue["source"], string> = {
  profile: "from profile",
  estimated: "estimated from your runs",
  default: "default — set it in your profile",
}

function ThresholdsCard({
  thresholds: t,
}: {
  thresholds: {
    max_hr: ThresholdValue
    resting_hr: ThresholdValue
    lthr: ThresholdValue
    threshold_speed_mps: ThresholdValue
    critical_power_w?: ThresholdValue | null
  }
}) {
  const rows = [
    { label: "Max HR", v: t.max_hr, fmt: (x: number) => `${fmtNum(x)} bpm` },
    {
      label: "Resting HR",
      v: t.resting_hr,
      fmt: (x: number) => `${fmtNum(x)} bpm`,
    },
    {
      label: "Threshold HR",
      v: t.lthr,
      fmt: (x: number) => `${fmtNum(x)} bpm`,
    },
    {
      label: "Threshold pace",
      v: t.threshold_speed_mps,
      fmt: (x: number) => fmtPace(x),
    },
    ...(t.critical_power_w
      ? [
          {
            label: "Critical power",
            v: t.critical_power_w,
            fmt: (x: number) => `${fmtNum(x)} W`,
          },
        ]
      : []),
  ]
  return (
    <Card className="gap-3">
      <CardHeader className="flex flex-row items-center justify-between">
        <CardTitle className="flex items-center gap-2 text-base">
          <HeartPulse className="size-4" /> Thresholds
        </CardTitle>
        <Button asChild variant="ghost" size="sm">
          <Link to="/settings" search={{ tab: "athlete" }}>
            <Settings2 className="size-3.5" /> Edit
          </Link>
        </Button>
      </CardHeader>
      <CardContent>
        <dl className="flex flex-col gap-2 text-sm">
          {rows.map((r) => (
            <div
              key={r.label}
              className="flex items-baseline justify-between gap-2"
            >
              <dt className="text-muted-foreground">{r.label}</dt>
              <dd className="text-right">
                <span className="font-medium tabular-nums">
                  {r.fmt(r.v.value)}
                </span>
                <span className="block text-[11px] text-muted-foreground">
                  {SOURCE_LABEL[r.v.source]}
                </span>
              </dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  )
}

function Onboarding({ name }: { name?: string | null }) {
  return (
    <div
      className="mx-auto flex max-w-2xl flex-col items-center gap-6 py-12 text-center"
      data-testid="dashboard"
    >
      <div className="flex size-16 items-center justify-center rounded-2xl bg-primary text-primary-foreground">
        <Footprints className="size-8" />
      </div>
      <div className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight">
          Welcome{name ? `, ${name}` : ""}
        </h1>
        <p className="text-muted-foreground">
          Upload your Garmin runs (TCX, FIT or your whole Garmin export) to
          unlock F1-style telemetry, fitness & form tracking, personal records,
          race predictions and coaching insights.
        </p>
      </div>
      <UploadDialog
        trigger={
          <Button size="lg">
            <Upload className="size-4" /> Upload your first runs
          </Button>
        }
      />
      <ol className="grid gap-3 text-left text-sm sm:grid-cols-3">
        <li className="rounded-lg border p-3">
          <p className="font-semibold">1 · Export</p>
          <p className="text-muted-foreground">
            Your whole history: Garmin account → Data Management → Export Your
            Data. Or single runs: activity → ⚙ → Export.
          </p>
        </li>
        <li className="rounded-lg border p-3">
          <p className="font-semibold">2 · Upload</p>
          <p className="text-muted-foreground">
            Drop many files at once; duplicates are skipped.
          </p>
        </li>
        <li className="rounded-lg border p-3">
          <p className="font-semibold">3 · Calibrate</p>
          <p className="text-muted-foreground">
            Add max/resting HR in{" "}
            <Link
              to="/settings"
              search={{ tab: "athlete" }}
              className="underline underline-offset-2"
            >
              your athlete profile
            </Link>{" "}
            for accurate zones.
          </p>
        </li>
      </ol>
    </div>
  )
}
