/**
 * Training plans: streaming client for the AI jobs and display helpers.
 *
 * Creating, reviewing and regenerating a plan run as server-side jobs; the
 * POST answers with Server-Sent Events (`start`, `status`, `progress`, then
 * `done` or `error`). The job keeps running if the page is closed, so the
 * page can resume by polling `GET /plans/jobs/{id}`.
 */
import type { PlanStep, PlanWeekView, PlanWorkout } from "@/client"
import { postEventStream } from "@/lib/sse"

export interface PlanProgress {
  jobId?: string
  stage: string
  message?: string
  weeksDone: number
  weeksTotal: number
  attempt?: number
}

export interface PlanJobHandlers {
  onProgress: (update: Partial<PlanProgress>) => void
}

/** Runs a plan job; resolves with the plan id or rejects with its error. */
export async function runPlanJob(
  path: string,
  body: unknown,
  { onProgress }: PlanJobHandlers,
  signal?: AbortSignal,
): Promise<string> {
  let planId: string | null = null
  let failure: string | null = null
  await postEventStream(
    path,
    body,
    (event, data) => {
      switch (event) {
        case "start":
          onProgress({ jobId: data.job_id })
          break
        case "status":
          onProgress({
            stage: data.stage,
            message: data.message,
            attempt: data.attempt,
          })
          break
        case "progress":
          onProgress({
            weeksDone: data.weeks_done,
            weeksTotal: data.weeks_total,
          })
          break
        case "done":
          planId = data.plan_id
          break
        case "error":
          failure = data.message
          break
      }
    },
    { signal, fallback: "The plan could not be prepared" },
  )
  if (failure) throw new Error(failure)
  if (!planId) throw new Error("The connection was interrupted")
  return planId
}

export const STAGE_LABELS: Record<string, string> = {
  reading: "Reading your training history",
  designing: "Designing your weeks",
  reviewing: "Reviewing last week",
  thinking: "Thinking it through",
  fixing: "Double-checking the plan against the safety rules",
  saving: "Saving",
}

/** Monday-first, matching the backend (0 = Monday). */
export const DAYS = [
  { value: 0, short: "Mon", long: "Monday" },
  { value: 1, short: "Tue", long: "Tuesday" },
  { value: 2, short: "Wed", long: "Wednesday" },
  { value: 3, short: "Thu", long: "Thursday" },
  { value: 4, short: "Fri", long: "Friday" },
  { value: 5, short: "Sat", long: "Saturday" },
  { value: 6, short: "Sun", long: "Sunday" },
]

export const PHASE_LABELS: Record<PlanWeekView["phase"], string> = {
  base: "Base",
  build: "Build",
  peak: "Peak",
  taper: "Taper",
  race: "Race week",
  recovery: "Recovery",
}

export const WORKOUT_STYLES: Record<PlanWorkout["type"], string> = {
  easy: "border-l-emerald-500",
  recovery: "border-l-sky-400",
  long: "border-l-blue-600",
  tempo: "border-l-amber-500",
  intervals: "border-l-rose-500",
  race: "border-l-violet-600",
}

/** "2026-03-01" -> weekday index with Monday = 0 (local day, no UTC shift). */
export function weekday(isoDate: string): number {
  const [y, m, d] = isoDate.split("-").map(Number)
  return (new Date(y, m - 1, d).getDay() + 6) % 7
}

export function workoutSize(w: {
  distance_km?: number | null
  duration_min?: number | null
}): string {
  if (w.distance_km) return `${w.distance_km.toFixed(1).replace(/\.0$/, "")} km`
  if (w.duration_min) return `${Math.round(w.duration_min)} min`
  return ""
}

const STEP_KINDS: Record<PlanStep["kind"], string> = {
  warmup: "Warm-up",
  run: "Run",
  recovery: "Recovery",
  cooldown: "Cool-down",
}

/** "Run 1 km @ 4:10-4:20/km", "Recovery 90 s", "Warm-up until lap". */
export function stepLabel(s: PlanStep): string {
  let size = "until lap"
  if (s.distance_km)
    size =
      s.distance_km < 1
        ? `${Math.round(s.distance_km * 1000)} m`
        : `${+s.distance_km.toFixed(2)} km`
  else if (s.duration_min)
    size =
      s.duration_min < 1
        ? `${Math.round(s.duration_min * 60)} s`
        : `${+s.duration_min.toFixed(1)} min`
  const target = s.target_pace || s.target_hr
  return `${STEP_KINDS[s.kind]} ${size}${target ? ` @ ${target}` : ""}`
}

export const WORKOUT_LABELS: Record<PlanWorkout["type"], string> = {
  easy: "Easy",
  recovery: "Recovery",
  long: "Long run",
  tempo: "Tempo",
  intervals: "Intervals",
  race: "Race",
}

/** Calendar blocks: a tint of the workout colour, text stays foreground. */
export const WORKOUT_BLOCKS: Record<PlanWorkout["type"], string> = {
  easy: "border-emerald-500/70 bg-emerald-500/15",
  recovery: "border-sky-400/70 bg-sky-400/15",
  long: "border-blue-600/80 bg-blue-600/20",
  tempo: "border-amber-500/80 bg-amber-500/20",
  intervals: "border-rose-500/80 bg-rose-500/20",
  race: "border-violet-600/90 bg-violet-600/25",
}

/** Distance of a workout, estimating time-only ones at 6 min/km. */
export function workoutKm(w: {
  distance_km?: number | null
  duration_min?: number | null
}): number {
  return w.distance_km || (w.duration_min ? w.duration_min / 6 : 0)
}

/** Local ISO date (YYYY-MM-DD) of `d`, or today. */
export function isoDay(d: Date = new Date()): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`
}

/** "2026-03-01" + n days, on the local calendar. */
export function addDays(isoDate: string, days: number): string {
  const [y, m, d] = isoDate.split("-").map(Number)
  return isoDay(new Date(y, m - 1, d + days))
}

export type Ambition = "steady" | "balanced" | "ambitious"

/** How hard the plan builds: shown in the wizard and the rebuild dialog. */
export const AMBITIONS: { value: Ambition; label: string; hint: string }[] = [
  {
    value: "steady",
    label: "Steady",
    hint: "Gentle, even progression over the whole plan, after a short base phase.",
  },
  {
    value: "balanced",
    label: "Balanced",
    hint: "The long run grows about 1 km a week, to 19 km for a half marathon.",
  },
  {
    value: "ambitious",
    label: "Ambitious",
    hint: "The long run grows as fast as the safety rule allows (+10% a run), to 21 km for a half marathon. Bigger weeks, harder sessions.",
  },
]
