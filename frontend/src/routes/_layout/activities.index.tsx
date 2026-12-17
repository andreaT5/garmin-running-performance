import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import {
  ArrowDown,
  ArrowUp,
  ChevronLeft,
  ChevronRight,
  Footprints,
  GitCompareArrows,
  Search,
  X,
} from "lucide-react"
import { useEffect, useState } from "react"

import { ActivitiesService, type ActivityPublic } from "@/client"
import { UploadDialog } from "@/components/Activity/UploadDialog"
import { RouteThumb } from "@/components/Common/RouteThumb"
import { WorkoutBadge } from "@/components/Common/WorkoutBadge"
import { useChartPalette } from "@/components/charts/palette"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import {
  fmtDate,
  fmtDuration,
  fmtKm,
  fmtNum,
  fmtPace,
  TZ,
  WORKOUT_LABELS,
  WORKOUT_TYPES,
  type WorkoutTypeKey,
} from "@/lib/format"
import { cn } from "@/lib/utils"

type SortKey =
  | "start_time"
  | "distance_m"
  | "moving_time_s"
  | "avg_speed_mps"
  | "training_load"
type Sort = SortKey | `-${SortKey}`

interface ListSearch {
  page?: number
  q?: string
  type?: WorkoutTypeKey
  sort?: Sort
  /** Single local day, YYYY-MM-DD */
  day?: string
}

const PAGE_SIZE = 25
const SORTS: SortKey[] = [
  "start_time",
  "distance_m",
  "moving_time_s",
  "avg_speed_mps",
  "training_load",
]

export const Route = createFileRoute("/_layout/activities/")({
  component: Activities,
  validateSearch: (s: Record<string, unknown>): ListSearch => {
    const sort = typeof s.sort === "string" ? s.sort : undefined
    const type = typeof s.type === "string" ? s.type : undefined
    return {
      page: Number(s.page) > 1 ? Math.floor(Number(s.page)) : undefined,
      q: typeof s.q === "string" && s.q ? s.q : undefined,
      type: WORKOUT_TYPES.includes(type as WorkoutTypeKey)
        ? (type as WorkoutTypeKey)
        : undefined,
      sort:
        sort && SORTS.includes(sort.replace(/^-/, "") as SortKey)
          ? (sort as Sort)
          : undefined,
      day:
        typeof s.day === "string" && /^\d{4}-\d{2}-\d{2}$/.test(s.day)
          ? s.day
          : undefined,
    }
  },
  head: () => ({ meta: [{ title: "Activities - Running Performance" }] }),
})

function Activities() {
  const search = Route.useSearch()
  const navigate = useNavigate({ from: Route.fullPath })
  const palette = useChartPalette()
  const page = search.page ?? 1
  const sort: Sort = search.sort ?? "-start_time"
  const [q, setQ] = useState(search.q ?? "")
  const [selected, setSelected] = useState<string[]>([])

  useEffect(() => {
    const t = setTimeout(() => {
      if ((search.q ?? "") !== q)
        navigate({
          search: (s) => ({ ...s, q: q || undefined, page: undefined }),
        })
    }, 300)
    return () => clearTimeout(t)
  }, [q, search.q, navigate])

  const query = useQuery({
    queryKey: [
      "activities",
      { page, q: search.q, type: search.type, sort, day: search.day },
    ],
    queryFn: async () =>
      (
        await ActivitiesService.readActivities({
          query: {
            skip: (page - 1) * PAGE_SIZE,
            limit: PAGE_SIZE,
            q: search.q,
            workout_type: search.type,
            sort,
            start: search.day,
            end: search.day,
            tz: TZ,
          },
        })
      ).data,
    placeholderData: keepPreviousData,
  })

  const count = query.data?.count ?? 0
  const pages = Math.max(1, Math.ceil(count / PAGE_SIZE))

  const setSort = (key: SortKey) => {
    const next: Sort = sort === `-${key}` ? key : (`-${key}` as Sort)
    navigate({
      search: (s) => ({
        ...s,
        sort: next === "-start_time" ? undefined : next,
        page: undefined,
      }),
    })
  }

  const toggle = (id: string) =>
    setSelected((s) =>
      s.includes(id) ? s.filter((x) => x !== id) : [...s.slice(-1), id],
    )

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Activities</h1>
          <p className="text-muted-foreground">
            {count} runs · click a run for full telemetry, select two to compare
          </p>
        </div>
        <div className="flex gap-2">
          {selected.length === 2 && (
            <Button asChild variant="outline">
              <Link to="/compare" search={{ a: selected[0], b: selected[1] }}>
                <GitCompareArrows className="size-4" /> Compare selected
              </Link>
            </Button>
          )}
          <UploadDialog />
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-xs">
          <Search className="absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search name or notes…"
            className="pl-8"
            aria-label="Search activities"
          />
        </div>
        <Select
          value={search.type ?? "all"}
          onValueChange={(v) =>
            navigate({
              search: (s) => ({
                ...s,
                type: v === "all" ? undefined : (v as WorkoutTypeKey),
                page: undefined,
              }),
            })
          }
        >
          <SelectTrigger className="w-[160px]" aria-label="Workout type">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All types</SelectItem>
            {WORKOUT_TYPES.map((t) => (
              <SelectItem key={t} value={t}>
                {WORKOUT_LABELS[t]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {search.day && (
          <Button
            variant="secondary"
            size="sm"
            onClick={() =>
              navigate({ search: (s) => ({ ...s, day: undefined }) })
            }
          >
            {fmtDate(search.day)} <X className="size-3.5" />
          </Button>
        )}
      </div>

      {query.isLoading ? (
        <div className="flex flex-col gap-2">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="h-12" />
          ))}
        </div>
      ) : count === 0 ? (
        <EmptyState filtered={!!(search.q || search.type || search.day)} />
      ) : (
        <div
          className={cn("rounded-lg border", query.isFetching && "opacity-80")}
        >
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-8" />
                <SortHead
                  label="Date"
                  k="start_time"
                  sort={sort}
                  onSort={setSort}
                />
                <TableHead>Activity</TableHead>
                <SortHead
                  label="Distance"
                  k="distance_m"
                  sort={sort}
                  onSort={setSort}
                  right
                />
                <SortHead
                  label="Time"
                  k="moving_time_s"
                  sort={sort}
                  onSort={setSort}
                  right
                />
                <SortHead
                  label="Pace"
                  k="avg_speed_mps"
                  sort={sort}
                  onSort={setSort}
                  right
                />
                <TableHead className="hidden text-right md:table-cell">
                  GAP
                </TableHead>
                <TableHead className="hidden text-right md:table-cell">
                  HR
                </TableHead>
                <TableHead className="hidden text-right lg:table-cell">
                  Elev
                </TableHead>
                <SortHead
                  label="Load"
                  k="training_load"
                  sort={sort}
                  onSort={setSort}
                  right
                />
              </TableRow>
            </TableHeader>
            <TableBody>
              {query.data?.data.map((a: ActivityPublic) => (
                <TableRow
                  key={a.id}
                  className="tabular-nums"
                  data-state={selected.includes(a.id) ? "selected" : undefined}
                >
                  <TableCell>
                    <Checkbox
                      checked={selected.includes(a.id)}
                      onCheckedChange={() => toggle(a.id)}
                      aria-label={`Select ${a.name} for comparison`}
                    />
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-muted-foreground">
                    {fmtDate(a.start_time)}
                  </TableCell>
                  <TableCell>
                    <Link
                      to="/activities/$activityId"
                      params={{ activityId: a.id }}
                      className="flex min-w-0 items-center gap-3"
                    >
                      <RouteThumb
                        points={a.route_preview}
                        color={palette.workout[a.workout_type ?? "easy"]}
                      />
                      <span className="flex min-w-0 flex-col">
                        <span className="truncate font-medium hover:underline">
                          {a.name}
                        </span>
                        <span className="mt-0.5">
                          <WorkoutBadge type={a.workout_type ?? "easy"} />
                        </span>
                      </span>
                    </Link>
                  </TableCell>
                  <TableCell className="text-right font-medium">
                    {fmtKm(a.distance_m)} km
                  </TableCell>
                  <TableCell className="text-right">
                    {fmtDuration(a.moving_time_s)}
                  </TableCell>
                  <TableCell className="text-right">
                    {fmtPace(a.avg_speed_mps)}
                  </TableCell>
                  <TableCell className="hidden text-right md:table-cell">
                    {fmtPace(a.gap_speed_mps, false)}
                  </TableCell>
                  <TableCell className="hidden text-right md:table-cell">
                    {fmtNum(a.avg_hr)}
                  </TableCell>
                  <TableCell className="hidden text-right lg:table-cell">
                    {a.elevation_gain_m != null
                      ? `+${fmtNum(a.elevation_gain_m)} m`
                      : "--"}
                  </TableCell>
                  <TableCell className="text-right">
                    {fmtNum(a.training_load)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      {pages > 1 && (
        <div className="flex items-center justify-end gap-2 text-sm">
          <span className="text-muted-foreground">
            Page {page} of {pages}
          </span>
          <Button
            variant="outline"
            size="icon-sm"
            disabled={page <= 1}
            aria-label="Previous page"
            onClick={() =>
              navigate({
                search: (s) => ({
                  ...s,
                  page: page - 1 > 1 ? page - 1 : undefined,
                }),
              })
            }
          >
            <ChevronLeft className="size-4" />
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
            disabled={page >= pages}
            aria-label="Next page"
            onClick={() =>
              navigate({ search: (s) => ({ ...s, page: page + 1 }) })
            }
          >
            <ChevronRight className="size-4" />
          </Button>
        </div>
      )}
    </div>
  )
}

function SortHead({
  label,
  k,
  sort,
  onSort,
  right,
}: {
  label: string
  k: SortKey
  sort: Sort
  onSort: (k: SortKey) => void
  right?: boolean
}) {
  const active = sort.replace(/^-/, "") === k
  const desc = sort.startsWith("-")
  return (
    <TableHead
      className={cn(right && "text-right")}
      aria-sort={active ? (desc ? "descending" : "ascending") : "none"}
    >
      <button
        type="button"
        onClick={() => onSort(k)}
        className={cn(
          "inline-flex items-center gap-1 uppercase tracking-wider hover:text-foreground",
          active && "text-foreground",
        )}
      >
        {label}
        {active &&
          (desc ? (
            <ArrowDown className="size-3" />
          ) : (
            <ArrowUp className="size-3" />
          ))}
      </button>
    </TableHead>
  )
}

function EmptyState({ filtered }: { filtered: boolean }) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed py-16 text-center">
      <Footprints className="size-10 text-muted-foreground" />
      {filtered ? (
        <p className="text-muted-foreground">
          No activities match these filters.
        </p>
      ) : (
        <>
          <div>
            <p className="font-semibold">No runs yet</p>
            <p className="text-sm text-muted-foreground">
              Drop TCX/FIT files from Garmin Connect, or your full Garmin
              account export.
            </p>
          </div>
          <UploadDialog />
        </>
      )}
    </div>
  )
}
