import { useQuery } from "@tanstack/react-query"
import { createFileRoute, Link } from "@tanstack/react-router"
import { Trophy } from "lucide-react"
import { useState } from "react"

import type { RecordEntry } from "@/client"
import { Segmented } from "@/components/Common/Segmented"
import { StatTile } from "@/components/Common/StatTile"
import { useChartPalette } from "@/components/charts/palette"
import { MeanMaxChart, ProgressionChart } from "@/components/Records/Charts"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { recordsQuery } from "@/hooks/queries"
import {
  fmtDate,
  fmtDuration,
  fmtKm,
  fmtNum,
  fmtPace,
  fmtPaceSec,
} from "@/lib/format"
import { cn } from "@/lib/utils"

export const Route = createFileRoute("/_layout/records")({
  component: RecordsPage,
  head: () => ({ meta: [{ title: "Records - Running Performance" }] }),
})

function RecordsPage() {
  const palette = useChartPalette()
  const { data, isLoading } = useQuery(recordsQuery())
  const [selected, setSelected] = useState<number | null>(null)
  const [curve, setCurve] = useState<"speed" | "power">("speed")

  if (isLoading || !data) {
    return (
      <div className="flex flex-col gap-4">
        <Skeleton className="h-10 w-60" />
        <Skeleton className="h-80" />
      </div>
    )
  }

  const efforts = data.best_efforts.filter((e) => e.all_time)
  const sel =
    efforts.find((e) => e.distance_m === selected) ??
    efforts.find((e) => e.history.length > 1) ??
    efforts[0]
  const hasPower = data.power_curve.all_time.length > 0

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">
          Records & performance
        </h1>
        <p className="text-muted-foreground">
          Personal bests, performance curves, race predictions and training
          paces.
        </p>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile
          label="VDOT"
          value={fmtNum(data.vdot, 1)}
          hint="Jack Daniels' running fitness index, from your best effort of the last 90 days"
        />
        <StatTile
          label="VO₂max estimate"
          value={fmtNum(data.vo2max_estimate, 1)}
          unit="ml/kg/min"
          hint="Median of recent per-run estimates (speed vs heart-rate reserve)"
        />
        <StatTile
          label="VDOT source"
          value={
            data.vdot_effort_distance_m
              ? `${fmtKm(data.vdot_effort_distance_m, 1)} km`
              : "--"
          }
          hint={
            data.vdot_source
              ? `Effort on ${fmtDate(data.vdot_source.date)}`
              : undefined
          }
        >
          {data.vdot_effort_time_s != null && (
            <span className="text-xs text-muted-foreground tabular-nums">
              in {fmtDuration(data.vdot_effort_time_s)}
              {data.vdot_source && (
                <>
                  {" · "}
                  <Link
                    to="/activities/$activityId"
                    params={{ activityId: data.vdot_source.activity_id }}
                    className="underline-offset-2 hover:underline"
                  >
                    open
                  </Link>
                </>
              )}
            </span>
          )}
        </StatTile>
        <StatTile label="Distances with PRs" value={efforts.length} />
      </div>

      <div className="grid gap-4 xl:grid-cols-5">
        <Card className="xl:col-span-3">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Trophy className="size-4" /> Personal bests
            </CardTitle>
            <CardDescription>
              Fastest segment of any run (not just whole activities). Click a
              row to see its progression.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {efforts.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                Upload runs to see records.
              </p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Distance</TableHead>
                    <TableHead className="text-right">All time</TableHead>
                    <TableHead className="text-right">Pace</TableHead>
                    <TableHead className="text-right">Last 365 d</TableHead>
                    <TableHead className="text-right">Last 90 d</TableHead>
                    <TableHead>Date</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {efforts.map((e) => (
                    <TableRow
                      key={e.distance_m}
                      onClick={() => setSelected(e.distance_m)}
                      className={cn(
                        "cursor-pointer tabular-nums",
                        sel?.distance_m === e.distance_m && "bg-accent/60",
                      )}
                    >
                      <TableCell className="font-medium">{e.label}</TableCell>
                      <TableCell className="text-right font-semibold">
                        <EntryTime entry={e.all_time} />
                      </TableCell>
                      <TableCell className="text-right text-muted-foreground">
                        {e.all_time
                          ? fmtPace(e.distance_m / e.all_time.value, false)
                          : "--"}
                      </TableCell>
                      <TableCell className="text-right">
                        <EntryTime
                          entry={e.last_365}
                          highlight={e.last_365?.value === e.all_time?.value}
                        />
                      </TableCell>
                      <TableCell className="text-right">
                        <EntryTime
                          entry={e.last_90}
                          highlight={e.last_90?.value === e.all_time?.value}
                        />
                      </TableCell>
                      <TableCell className="text-muted-foreground">
                        {e.all_time && (
                          <Link
                            to="/activities/$activityId"
                            params={{ activityId: e.all_time.activity_id }}
                            className="hover:underline"
                            onClick={(ev) => ev.stopPropagation()}
                          >
                            {fmtDate(e.all_time.date)}
                          </Link>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle>
              {sel ? `${sel.label} progression` : "Progression"}
            </CardTitle>
            <CardDescription>
              Faster is up · dots are monthly bests, the step line is your PR
            </CardDescription>
          </CardHeader>
          <CardContent>
            {sel ? (
              <ProgressionChart record={sel} palette={palette} />
            ) : (
              <p className="text-sm text-muted-foreground">No data</p>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle>
              Mean-maximal {curve === "speed" ? "pace" : "power"} curve
            </CardTitle>
            <CardDescription>
              Your best average {curve === "speed" ? "pace" : "power"} for every
              duration from 5 s to 4 h. Gaps between the windows show where
              fitness was gained or lost.
            </CardDescription>
          </div>
          {hasPower && (
            <Segmented
              ariaLabel="Curve"
              value={curve}
              onChange={setCurve}
              options={[
                { value: "speed", label: "Pace" },
                { value: "power", label: "Power" },
              ]}
            />
          )}
        </CardHeader>
        <CardContent>
          <MeanMaxChart
            curves={curve === "speed" ? data.speed_curve : data.power_curve}
            kind={curve}
            palette={palette}
          />
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Race predictions</CardTitle>
            <CardDescription>
              Three independent models: Daniels VDOT, Riegel extrapolation from
              your best effort, and your VO₂max estimate. Agreement =
              confidence.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Race</TableHead>
                  <TableHead className="text-right">VDOT</TableHead>
                  <TableHead className="text-right">Riegel</TableHead>
                  <TableHead className="text-right">VO₂max</TableHead>
                  <TableHead className="text-right">Pace (VDOT)</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.predictions.map((r) => (
                  <TableRow key={r.distance_m} className="tabular-nums">
                    <TableCell className="font-medium">{r.label}</TableCell>
                    <TableCell className="text-right font-semibold">
                      {fmtDuration(r.vdot_time_s)}
                    </TableCell>
                    <TableCell className="text-right">
                      {fmtDuration(r.riegel_time_s)}
                    </TableCell>
                    <TableCell className="text-right">
                      {fmtDuration(r.vo2max_time_s)}
                    </TableCell>
                    <TableCell className="text-right text-muted-foreground">
                      {r.vdot_time_s
                        ? `${fmtPaceSec(r.vdot_time_s / (r.distance_m / 1000))} /km`
                        : "--"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Training paces</CardTitle>
            <CardDescription>
              Daniels intensities for your current VDOT
            </CardDescription>
          </CardHeader>
          <CardContent>
            {data.training_paces.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                Run a hard effort of at least 1.5 km to unlock training paces.
              </p>
            ) : (
              <ul className="flex flex-col gap-3">
                {data.training_paces.map((t, i) => (
                  <li key={t.name} className="flex items-center gap-3">
                    <span
                      aria-hidden
                      className="h-8 w-1.5 rounded-full"
                      style={{ background: palette.zones[Math.min(i, 4)] }}
                    />
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-semibold">{t.name}</p>
                      <p className="truncate text-xs text-muted-foreground">
                        {t.description}
                      </p>
                    </div>
                    <span className="font-mono text-sm font-semibold tabular-nums">
                      {fmtPaceSec(1000 / t.min_speed_mps)}
                      {Math.abs(t.max_speed_mps - t.min_speed_mps) > 0.01 &&
                        `–${fmtPaceSec(1000 / t.max_speed_mps)}`}
                      <span className="ml-1 text-xs font-normal text-muted-foreground">
                        /km
                      </span>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

function EntryTime({
  entry,
  highlight,
}: {
  entry?: RecordEntry | null
  highlight?: boolean
}) {
  if (!entry) return <span className="text-muted-foreground">--</span>
  return (
    <span
      className={cn(highlight && "font-semibold")}
      title={fmtDate(entry.date)}
    >
      {fmtDuration(entry.value)}
      {highlight && (
        <Trophy
          className="ml-1 inline size-3 text-[#f2a600]"
          aria-label="All-time best"
        />
      )}
    </span>
  )
}
