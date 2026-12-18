import { CircleCheck, Info, TriangleAlert } from "lucide-react"

import type { PlanDetail } from "@/client"
import { Card, CardContent } from "@/components/ui/card"
import { addDays, workoutKm } from "@/lib/plans"

type Category = "5k" | "10k" | "half" | "marathon"
type Level = "ok" | "warn" | "info"

interface Item {
  label: string
  value: string
  detail: string
  level: Level
}

const NAMES: Record<Category, string> = {
  "5k": "a 5K",
  "10k": "a 10K",
  half: "a half marathon",
  marathon: "a marathon",
}
// Usual ranges in coaching practice
const LONG_RUN: Record<Category, [number, number]> = {
  "5k": [8, 14],
  "10k": [12, 18],
  half: [16, 22],
  marathon: [29, 35],
}
const MIN_DAYS: Record<Category, number> = {
  "5k": 2,
  "10k": 3,
  half: 3,
  marathon: 4,
}
const TAPER_DAYS: Record<Category, [number, number]> = {
  "5k": [5, 10],
  "10k": [7, 13],
  half: [10, 15],
  marathon: [14, 22],
}
const SESSION_WINDOW_DAYS = 30
const STUDY = "https://pmc.ncbi.nlm.nih.gov/articles/PMC12421110/"

function category(distanceM: number): Category {
  if (distanceM <= 7000) return "5k"
  if (distanceM <= 15000) return "10k"
  if (distanceM <= 30000) return "half"
  return "marathon"
}

function daysBetween(a: string, b: string): number {
  const [y1, m1, d1] = a.split("-").map(Number)
  const [y2, m2, d2] = b.split("-").map(Number)
  return Math.round(
    (new Date(y2, m2 - 1, d2).getTime() - new Date(y1, m1 - 1, d1).getTime()) /
      864e5,
  )
}

const km = (n: number) => `${+n.toFixed(1)} km`

/** How the plan compares with usual practice for the race distance. */
export function planCheck(plan: PlanDetail): Item[] {
  const cat = category(plan.race_distance_m)
  const raceKm = plan.race_distance_m / 1000
  const runs = plan.weeks
    .flatMap((w) => w.workouts)
    .filter((w) => w.type !== "race")
    .sort((a, b) => a.date.localeCompare(b.date))
  const items: Item[] = []

  const longest = Math.max(0, ...runs.map(workoutKm))
  const [low, high] = LONG_RUN[cat]
  items.push({
    label: "Longest run",
    value: km(longest),
    level: longest >= low ? "ok" : "warn",
    detail:
      longest >= low
        ? `Enough for ${NAMES[cat]} (usually ${low}-${high} km).`
        : `${NAMES[cat][0].toUpperCase()}${NAMES[cat].slice(1)} usually needs long runs of ${low}-${high} km.`,
  })

  const minDays = MIN_DAYS[cat]
  items.push({
    label: "Runs a week",
    value: String(plan.days_per_week),
    level: plan.days_per_week >= minDays ? "ok" : "warn",
    detail:
      plan.days_per_week >= minDays
        ? `Fine for ${NAMES[cat]}.`
        : `At least ${minDays} make ${NAMES[cat]} much more comfortable.`,
  })

  // The taper: the trailing taper and race weeks
  let first = plan.weeks.length
  while (first > 0 && ["taper", "race"].includes(plan.weeks[first - 1].phase))
    first -= 1
  if (first < plan.weeks.length) {
    const days = daysBetween(plan.weeks[first].start_date, plan.race_date) + 1
    const [lo, hi] = TAPER_DAYS[cat]
    items.push({
      label: "Taper",
      value: `${days} days`,
      level: days >= lo && days <= hi ? "ok" : "warn",
      detail:
        days > hi
          ? `Longer than the usual ${lo}-${hi} days: fitness fades in a long taper.`
          : days < lo
            ? `Shorter than the usual ${lo}-${hi} days.`
            : `In the usual ${lo}-${hi} days.`,
    })
  }

  // Single-session spikes (Garmin-RUNSAFE). Only runs whose 30 days are all
  // in the plan: the first ones build on runs before it, which the app
  // checked when it made the plan.
  let spike: { pct: number; date: string } | null = null
  for (const [i, w] of runs.entries()) {
    const from = addDays(w.date, -SESSION_WINDOW_DAYS)
    if (from < plan.start_date) continue
    const before = runs.slice(0, i).filter((x) => x.date >= from)
    if (!before.length) continue
    const ref = Math.max(...before.map(workoutKm))
    const size = workoutKm(w)
    if (size <= Math.max(ref * 1.1, 5) + 0.25) continue
    const pct = Math.round((size / ref - 1) * 100)
    if (!spike || pct > spike.pct) spike = { pct, date: w.date }
  }
  items.push({
    label: "Biggest jump in a single run",
    value: spike ? `+${spike.pct}%` : "Within 10%",
    level: spike ? "warn" : "ok",
    detail: spike
      ? `On ${spike.date}, a run more than 10% longer than the longest of the previous 30 days: the kind of session that raises injury risk.`
      : "No run is more than 10% longer than the longest of the previous 30 days.",
  })

  const peak = Math.max(
    0,
    ...plan.weeks.map((w) =>
      w.phase === "race" ? w.planned_km - raceKm : w.planned_km,
    ),
  )
  items.push({
    label: "Biggest week",
    value: km(peak),
    level: "info",
    detail: "Planned volume of the heaviest week.",
  })
  return items
}

const ICONS: Record<Level, React.ReactNode> = {
  ok: (
    <CircleCheck
      className="size-4 shrink-0 text-emerald-600"
      aria-label="Looks right"
    />
  ),
  warn: (
    <TriangleAlert
      className="size-4 shrink-0 text-amber-600"
      aria-label="Worth a look"
    />
  ),
  info: <Info className="size-4 shrink-0 text-muted-foreground" aria-hidden />,
}

export function PlanCheck({ plan }: { plan: PlanDetail }) {
  const items = planCheck(plan)
  return (
    <Card data-testid="plan-check">
      <CardContent className="flex flex-col gap-3">
        <h3 className="font-semibold">Plan check</h3>
        <ul className="flex flex-col gap-2.5">
          {items.map((it) => (
            <li
              key={it.label}
              className="flex items-start gap-2.5"
              data-level={it.level}
            >
              <span className="mt-0.5">{ICONS[it.level]}</span>
              <span className="flex flex-col">
                <span className="text-sm">
                  <span className="font-medium">{it.label}:</span>{" "}
                  <span className="tabular-nums">{it.value}</span>
                </span>
                <span className="text-xs text-muted-foreground">
                  {it.detail}
                </span>
              </span>
            </li>
          ))}
        </ul>
        <p className="text-xs text-muted-foreground">
          Compared with usual coaching practice for the race distance and with{" "}
          <a
            href={STUDY}
            target="_blank"
            rel="noreferrer"
            className="underline underline-offset-2"
          >
            Garmin-RUNSAFE
          </a>
          , a study of 5,205 runners (BJSM 2025).
        </p>
      </CardContent>
    </Card>
  )
}
