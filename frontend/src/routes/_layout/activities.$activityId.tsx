import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import { ArrowLeft, GitCompareArrows, Watch } from "lucide-react"
import { useMemo, useState } from "react"

import type { ActivityDetail, ActivityStreams } from "@/client"
import {
  DeleteActivity,
  DownloadActivity,
  EditActivity,
} from "@/components/Activity/ActivityActions"
import { DriftScatter } from "@/components/Activity/DriftScatter"
import {
  lapRows,
  SegmentTable,
  splitRows,
} from "@/components/Activity/LapsTable"
import { SplitsChart } from "@/components/Activity/SplitsChart"
import { ZoneBars } from "@/components/Activity/ZoneBars"
import { DebriefCard } from "@/components/Coach/DebriefCard"
import { InsightsList } from "@/components/Common/InsightsList"
import { Segmented } from "@/components/Common/Segmented"
import { StatTile } from "@/components/Common/StatTile"
import { WorkoutBadge } from "@/components/Common/WorkoutBadge"
import { type MetricKey, useChartPalette } from "@/components/charts/palette"
import {
  availableChannels,
  CHANNEL_BY_KEY,
  DEFAULT_CHANNELS,
} from "@/components/Telemetry/channels"
import { SectorStats } from "@/components/Telemetry/SectorStats"
import { TelemetryContext, TelemetryStore } from "@/components/Telemetry/store"
import { TelemetryPanel } from "@/components/Telemetry/TelemetryPanel"
import { MapLegend, TrackMap } from "@/components/Telemetry/TrackMap"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { activityQuery, streamsQuery } from "@/hooks/queries"
import {
  EFFORT_LABELS,
  fmtDateTime,
  fmtDuration,
  fmtKm,
  fmtNum,
  fmtPace,
  fmtSigned,
  paceBand,
  zoneRange,
} from "@/lib/format"
import type { Num } from "@/lib/telemetry"

export const Route = createFileRoute("/_layout/activities/$activityId")({
  component: ActivityPage,
  head: () => ({ meta: [{ title: "Activity - Running Performance" }] }),
})

function ActivityPage() {
  const { activityId } = Route.useParams()
  const activity = useQuery(activityQuery(activityId))
  const streams = useQuery(streamsQuery(activityId))

  if (activity.isError || streams.isError) {
    return (
      <div className="flex flex-col items-start gap-3">
        <p className="text-muted-foreground">Activity not found.</p>
        <Button asChild variant="outline">
          <Link to="/activities">Back to activities</Link>
        </Button>
      </div>
    )
  }
  if (!activity.data || !streams.data) return <ActivitySkeleton />
  return <ActivityView activity={activity.data} streams={streams.data} />
}

function ActivitySkeleton() {
  return (
    <div className="flex flex-col gap-6">
      <Skeleton className="h-10 w-80" />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        {Array.from({ length: 6 }, (_, i) => (
          <Skeleton key={i} className="h-24" />
        ))}
      </div>
      <Skeleton className="h-[520px]" />
    </div>
  )
}

const STORAGE_KEY = "telemetry-channels"

function loadChannels(available: MetricKey[]): MetricKey[] {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null") as
      | MetricKey[]
      | null
    const picked = (saved ?? DEFAULT_CHANNELS).filter((k) =>
      available.includes(k),
    )
    if (picked.length) return picked
  } catch {
    /* ignore */
  }
  return available.slice(0, 4)
}

function ActivityView({
  activity: a,
  streams,
}: {
  activity: ActivityDetail
  streams: ActivityStreams
}) {
  const palette = useChartPalette()
  const [store] = useState(() => new TelemetryStore())
  const available = useMemo(() => availableChannels(streams), [streams])
  const [channels, setChannels] = useState<MetricKey[]>(() =>
    loadChannels(available),
  )
  const [smoothing, setSmoothing] = useState(5)
  const [mapMetric, setMapMetric] = useState<MetricKey>(
    available.includes("pace") ? "pace" : available[0],
  )

  const values = useMemo(() => {
    const out: Partial<Record<MetricKey, Num[]>> = {}
    for (const k of available) {
      out[k] = CHANNEL_BY_KEY[k].compute(streams, smoothing) ?? undefined
    }
    return out
  }, [available, streams, smoothing])

  const updateChannels = (c: MetricKey[]) => {
    setChannels(c)
    localStorage.setItem(STORAGE_KEY, JSON.stringify(c))
  }

  const mapOptions = (
    ["pace", "gap", "hr", "power", "grade", "cadence"] as MetricKey[]
  ).filter((k) => available.includes(k))
  const mapChannel = CHANNEL_BY_KEY[mapMetric]
  const efforts = Object.entries(a.best_efforts ?? {}).sort(
    ([x], [y]) => Number(x) - Number(y),
  )

  return (
    <TelemetryContext.Provider value={store}>
      <div className="flex flex-col gap-6">
        {/* Header */}
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 space-y-1">
            <Link
              to="/activities"
              className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
            >
              <ArrowLeft className="size-3.5" /> Activities
            </Link>
            <h1 className="truncate text-2xl font-bold tracking-tight">
              {a.name}
            </h1>
            <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              <span>{fmtDateTime(a.start_time)}</span>
              <WorkoutBadge type={a.workout_type ?? "easy"} />
              {a.workout_type !== a.workout_type_auto && (
                <span className="text-xs">(auto: {a.workout_type_auto})</span>
              )}
              {a.device && (
                <span className="flex items-center gap-1">
                  <Watch className="size-3.5" /> {a.device}
                </span>
              )}
              {a.rpe != null && <span>RPE {a.rpe}/10</span>}
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button asChild variant="outline" size="sm">
              <Link to="/compare" search={{ a: a.id }}>
                <GitCompareArrows className="size-3.5" /> Compare
              </Link>
            </Button>
            <EditActivity activity={a} />
            <DownloadActivity activity={a} />
            <DeleteActivity activity={a} />
          </div>
        </div>

        {/* KPIs */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <StatTile label="Distance" value={fmtKm(a.distance_m)} unit="km" />
          <StatTile
            label="Moving time"
            value={fmtDuration(a.moving_time_s)}
            hint={`Elapsed ${fmtDuration(a.elapsed_time_s)}${a.calories != null ? ` · ${fmtNum(a.calories)} kcal` : ""}`}
          />
          <StatTile
            label="Avg pace"
            value={fmtPace(a.avg_speed_mps, false)}
            unit="/km"
            accent={palette.metric.pace}
            hint={`Max ${fmtPace(a.max_speed_mps)} · variability ${fmtNum(a.pace_variability_pct, 1)}% · ${a.split_type ?? ""} split`}
          />
          <StatTile
            label="GAP"
            value={fmtPace(a.gap_speed_mps, false)}
            unit="/km"
            accent={palette.metric.gap}
            hint="Grade-adjusted pace: the flat-ground equivalent of your effort"
          />
          <StatTile
            label="Avg HR"
            value={fmtNum(a.avg_hr)}
            unit="bpm"
            accent={palette.metric.hr}
            hint={`Max ${fmtNum(a.max_hr)} bpm`}
          />
          <StatTile
            label="Training load"
            value={fmtNum(a.training_load)}
            hint={`TRIMP ${fmtNum(a.trimp)} · IF ${fmtNum(a.intensity_factor, 2)} — load is an hrTSS-like score (60 min at threshold = 100)`}
          />
          <StatTile
            label="Elevation"
            value={`+${fmtNum(a.elevation_gain_m)}`}
            unit="m"
            accent={palette.metric.elevation}
            hint={`−${fmtNum(a.elevation_loss_m)} m · ${fmtNum(a.altitude_min_m)}–${fmtNum(a.altitude_max_m)} m`}
          />
          <StatTile
            label="Cadence"
            value={fmtNum(a.avg_cadence_spm)}
            unit="spm"
            accent={palette.metric.cadence}
            hint={`Stride ${fmtNum(a.avg_stride_m, 2)} m · max ${fmtNum(a.max_cadence_spm)} spm`}
          />
          {a.has_power && (
            <StatTile
              label="Power"
              value={fmtNum(a.avg_power_w)}
              unit="W"
              accent={palette.metric.power}
              hint={`NP ${fmtNum(a.normalized_power_w)} W · max ${fmtNum(a.max_power_w)} W`}
            />
          )}
          <StatTile
            label="Efficiency"
            value={fmtNum(a.efficiency_factor, 2)}
            hint="Efficiency factor: GAP speed (m/min) per heartbeat. Higher = more aerobic fitness."
          />
          <StatTile
            label="Decoupling"
            value={
              a.decoupling_pct != null ? fmtSigned(a.decoupling_pct, 1) : "--"
            }
            unit="%"
            hint="Pace:HR drift between first and second half. < 5% indicates solid aerobic endurance."
          />
          <StatTile
            label="VO₂max est."
            value={fmtNum(a.vo2max_estimate, 1)}
            hint="Estimated from the speed / heart-rate relationship during steady running"
          />
        </div>

        {/* Telemetry */}
        <section id="telemetry" className="scroll-mt-20">
          <TelemetryPanel
            streams={streams}
            laps={a.laps}
            available={available}
            channels={channels}
            onChannelsChange={updateChannels}
            values={values}
            smoothing={smoothing}
            onSmoothingChange={setSmoothing}
            palette={palette}
          />
        </section>

        {/* Map + sector */}
        <div className="grid gap-4 lg:grid-cols-3">
          <div className="flex flex-col gap-2 lg:col-span-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold">Route</h2>
              {mapOptions.length > 0 && (
                <Segmented
                  ariaLabel="Colour the route by"
                  value={mapMetric}
                  onChange={setMapMetric}
                  options={mapOptions.map((k) => ({
                    value: k,
                    label: CHANNEL_BY_KEY[k].label,
                  }))}
                />
              )}
            </div>
            <TrackMap
              streams={streams}
              values={values[mapMetric]}
              invert={!!mapChannel?.inverse}
              palette={palette}
              className="h-[420px]"
            />
            {mapChannel && (
              <MapLegend
                palette={palette}
                lowLabel={mapChannel.lowLabel}
                highLabel={mapChannel.highLabel}
              />
            )}
          </div>
          <SectorStats streams={streams} />
        </div>

        {/* Laps & splits */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Laps & splits</CardTitle>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue={a.laps.length > 1 ? "laps" : "splits"}>
              <TabsList>
                <TabsTrigger value="laps">Laps ({a.laps.length})</TabsTrigger>
                <TabsTrigger value="splits">
                  Km splits ({a.splits.length})
                </TabsTrigger>
              </TabsList>
              <TabsContent value="laps" className="mt-3">
                <SegmentTable
                  rows={lapRows(a.laps)}
                  streams={streams}
                  avgSpeed={a.avg_speed_mps}
                  barColor={palette.metric.pace}
                />
              </TabsContent>
              <TabsContent
                value="splits"
                className="mt-3 grid gap-4 xl:grid-cols-2"
              >
                <SplitsChart
                  splits={a.splits}
                  avgSpeed={a.avg_speed_mps}
                  palette={palette}
                />
                <SegmentTable
                  rows={splitRows(a.splits)}
                  streams={streams}
                  avgSpeed={a.avg_speed_mps}
                  barColor={palette.metric.pace}
                />
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>

        {/* Zones */}
        <div className="grid grid-cols-[repeat(auto-fit,minmax(300px,1fr))] gap-4">
          {a.has_hr && (
            <Card>
              <CardHeader className="pb-0">
                <CardTitle className="text-base">Heart-rate zones</CardTitle>
              </CardHeader>
              <CardContent>
                <ZoneBars
                  seconds={a.hr_zones_s ?? []}
                  bands={a.hr_zone_bands}
                  formatBand={(b) =>
                    zoneRange(b.low, b.high, (v) => fmtNum(v), "bpm")
                  }
                  palette={palette}
                />
              </CardContent>
            </Card>
          )}
          <Card>
            <CardHeader className="pb-0">
              <CardTitle className="text-base">Pace zones</CardTitle>
            </CardHeader>
            <CardContent>
              <ZoneBars
                seconds={a.pace_zones_s ?? []}
                bands={a.pace_zone_bands}
                formatBand={(b) => paceBand(b.low, b.high)}
                palette={palette}
              />
            </CardContent>
          </Card>
          {a.has_power && (a.power_zones_s?.length ?? 0) > 0 && (
            <Card>
              <CardHeader className="pb-0">
                <CardTitle className="text-base">Power zones</CardTitle>
              </CardHeader>
              <CardContent>
                <ZoneBars
                  seconds={a.power_zones_s ?? []}
                  bands={a.power_zone_bands}
                  formatBand={(b) =>
                    zoneRange(b.low, b.high, (v) => fmtNum(v), "W")
                  }
                  palette={palette}
                />
              </CardContent>
            </Card>
          )}
        </div>

        {/* Drift + best efforts */}
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader className="pb-0">
              <CardTitle className="text-base">
                Cardiac drift · GAP vs HR
              </CardTitle>
              <p className="text-xs text-muted-foreground">
                Each dot is a moment of the run, coloured by elapsed time. Dots
                moving up at the same pace = drift (heat, fatigue, dehydration).
              </p>
            </CardHeader>
            <CardContent>
              <DriftScatter streams={streams} palette={palette} />
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base">
                Best efforts in this run
              </CardTitle>
            </CardHeader>
            <CardContent>
              {efforts.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  Too short for standard distances.
                </p>
              ) : (
                <ul className="divide-y text-sm">
                  {efforts.map(([key, e]) => (
                    <li key={key}>
                      <button
                        type="button"
                        className="flex w-full items-center justify-between gap-3 py-2 text-left hover:bg-accent/40"
                        title="Show this effort in the telemetry"
                        onClick={() => {
                          const i0 = streams.time_s.findIndex(
                            (t) => t >= e.start_s,
                          )
                          const target = e.start_m + Number(key)
                          let i1 = streams.distance_m.findIndex(
                            (d) => d >= target,
                          )
                          if (i1 < 0) i1 = streams.distance_m.length - 1
                          store.requestZoom([Math.max(0, i0), i1])
                          document
                            .getElementById("telemetry")
                            ?.scrollIntoView({ behavior: "smooth" })
                        }}
                      >
                        <span className="font-medium">
                          {EFFORT_LABELS[key] ?? `${key} m`}
                        </span>
                        <span className="ml-auto tabular-nums">
                          {fmtDuration(e.time_s)}
                        </span>
                        <span className="w-20 text-right text-muted-foreground tabular-nums">
                          {fmtPace(Number(key) / e.time_s)}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>

        {/* Coaching */}
        <section className="flex flex-col gap-3">
          <h2 className="text-lg font-semibold">Coaching insights</h2>
          <InsightsList insights={a.insights} />
        </section>

        <DebriefCard activityId={a.id} />

        {a.notes && (
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base">Notes</CardTitle>
            </CardHeader>
            <CardContent className="whitespace-pre-wrap text-sm">
              {a.notes}
            </CardContent>
          </Card>
        )}
      </div>
    </TelemetryContext.Provider>
  )
}
