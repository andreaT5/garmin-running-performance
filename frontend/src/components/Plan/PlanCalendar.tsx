import { Link } from "@tanstack/react-router"
import { Check, ChevronDown, Download, Footprints, Star, X } from "lucide-react"
import { useState } from "react"

import { PlansService, type PlanWeekView, type PlanWorkoutView } from "@/client"
import { partnerText, usePartnerName } from "@/components/Plan/partner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import useCustomToast from "@/hooks/useCustomToast"
import { saveResponse } from "@/lib/download"
import { fmtDate, fmtDuration, fmtKm, fmtShortDate } from "@/lib/format"
import {
  DAYS,
  PHASE_LABELS,
  stepLabel,
  WORKOUT_STYLES,
  weekday,
  workoutSize,
} from "@/lib/plans"
import { cn } from "@/lib/utils"
import { handleError } from "@/utils"

const STATUS_LABELS: Record<PlanWorkoutView["status"], string> = {
  done: "Done",
  missed: "Missed",
  today: "Today",
  upcoming: "Planned",
}

function StatusIcon({ status }: { status: PlanWorkoutView["status"] }) {
  if (status === "done")
    return <Check className="size-3.5 text-emerald-600" aria-label="Done" />
  if (status === "missed")
    return <X className="size-3.5 text-muted-foreground" aria-label="Missed" />
  if (status === "today")
    return (
      <span
        className="size-2 rounded-full bg-primary"
        role="img"
        aria-label="Today"
      />
    )
  return null
}

/** Download FIT workouts for a Garmin watch (one day, or a week as a zip). */
function GarminDownload({
  planId,
  day,
  week,
  label,
  fallbackName,
  className,
}: {
  planId: string
  day?: string
  week?: number
  label: string
  fallbackName: string
  className?: string
}) {
  const { showErrorToast } = useCustomToast()
  const [busy, setBusy] = useState(false)
  const download = async () => {
    setBusy(true)
    try {
      const res =
        day !== undefined
          ? await PlansService.downloadWorkoutFit({
              path: { id: planId, day },
              responseType: "blob",
            })
          : await PlansService.downloadWeekFit({
              path: { id: planId, index: week ?? 0 },
              responseType: "blob",
            })
      saveResponse(res, fallbackName)
    } catch (e) {
      handleError.call(showErrorToast, e as Error)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Button
      variant="outline"
      size="sm"
      onClick={download}
      disabled={busy}
      className={className}
    >
      <Download className="size-3.5" /> {label}
    </Button>
  )
}

function WorkoutSteps({ workout }: { workout: PlanWorkoutView }) {
  if (!workout.steps?.length) return null
  return (
    <ol className="flex flex-col gap-1 text-sm" aria-label="Workout steps">
      {workout.steps.map((block, i) =>
        (block.reps ?? 1) > 1 ? (
          <li key={i}>
            <span className="font-medium">{block.reps} ×</span>
            <ul className="ml-4 list-disc">
              {block.steps?.map((st, j) => (
                <li key={j}>{stepLabel(st)}</li>
              ))}
            </ul>
          </li>
        ) : (
          block.steps?.map((st, j) => (
            <li key={`${i}-${j}`}>{stepLabel(st)}</li>
          ))
        ),
      )}
    </ol>
  )
}

function WorkoutCard({
  workout,
  onOpen,
}: {
  workout: PlanWorkoutView
  onOpen: () => void
}) {
  const partner = partnerText(usePartnerName(), workout.partner_status)
  return (
    <button
      type="button"
      onClick={onOpen}
      data-testid="plan-workout"
      data-status={workout.status}
      className={cn(
        "flex w-full flex-col gap-0.5 rounded-md border border-l-4 bg-card px-2 py-1.5 text-left text-xs transition-colors hover:bg-accent",
        WORKOUT_STYLES[workout.type],
        workout.status === "missed" && "opacity-60",
        workout.status === "today" && "ring-2 ring-primary/40",
      )}
    >
      <span className="flex items-center justify-between gap-1">
        <span className="font-medium leading-tight">
          {workout.key && (
            <Star
              className="mr-0.5 inline size-3 -translate-y-px fill-current text-amber-500"
              aria-label="Key session"
            />
          )}
          {workout.title}
        </span>
        <StatusIcon status={workout.status} />
      </span>
      <span className="text-muted-foreground">
        {workoutSize(workout)}
        {workout.target_pace ? ` · ${workout.target_pace}` : ""}
      </span>
      {partner && (
        <span className="text-muted-foreground" data-testid="partner-status">
          {partner}
        </span>
      )}
    </button>
  )
}

export function WorkoutDialog({
  planId,
  workout,
  onClose,
}: {
  planId: string
  workout: PlanWorkoutView | null
  onClose: () => void
}) {
  const partnerName = usePartnerName()
  return (
    <Dialog open={!!workout} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        {workout && (
          <>
            <DialogHeader>
              <DialogTitle>{workout.title}</DialogTitle>
              <DialogDescription>
                {fmtDate(workout.date)} · {STATUS_LABELS[workout.status]}
              </DialogDescription>
            </DialogHeader>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
              {workoutSize(workout) && (
                <>
                  <dt className="text-muted-foreground">Volume</dt>
                  <dd>{workoutSize(workout)}</dd>
                </>
              )}
              {workout.target_pace && (
                <>
                  <dt className="text-muted-foreground">Pace</dt>
                  <dd>{workout.target_pace}</dd>
                </>
              )}
              {workout.target_hr && (
                <>
                  <dt className="text-muted-foreground">Heart rate</dt>
                  <dd>{workout.target_hr}</dd>
                </>
              )}
              {partnerName && workout.partner_status && (
                <>
                  <dt className="text-muted-foreground">{partnerName}</dt>
                  <dd>{STATUS_LABELS[workout.partner_status]}</dd>
                </>
              )}
            </dl>
            {workout.description && (
              <p className="text-sm whitespace-pre-line">
                {workout.description}
              </p>
            )}
            <WorkoutSteps workout={workout} />
            <div className="flex flex-col gap-1">
              <GarminDownload
                planId={planId}
                day={workout.date}
                label="Download for Garmin (.fit)"
                fallbackName={`${workout.date}.fit`}
                className="self-start"
              />
              <p className="text-xs text-muted-foreground">
                Connect the watch over USB and copy the file into its
                GARMIN/NewFiles folder: it appears among the watch's workouts.
              </p>
            </div>
            {!!workout.activities?.length && (
              <div className="flex flex-col gap-1.5">
                <p className="text-xs font-medium text-muted-foreground">
                  What you ran
                </p>
                {workout.activities.map((a) => (
                  <Link
                    key={a.id}
                    to="/activities/$activityId"
                    params={{ activityId: a.id }}
                    className="flex items-center gap-2 text-sm text-primary underline-offset-2 hover:underline"
                  >
                    <Footprints className="size-3.5" />
                    {a.name} · {fmtKm(a.distance_m, 1)} km ·{" "}
                    {fmtDuration(a.moving_time_s)}
                  </Link>
                ))}
              </div>
            )}
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}

function Week({
  planId,
  week,
  onOpen,
}: {
  planId: string
  week: PlanWeekView
  onOpen: (w: PlanWorkoutView) => void
}) {
  const byDay = DAYS.map((d) =>
    week.workouts.filter((w) => weekday(w.date) === d.value),
  )
  const past = !week.is_current && week.end_date < today()
  return (
    <section
      className={cn(
        "flex flex-col gap-2 rounded-xl border p-3",
        week.is_current && "border-primary/50 bg-primary/5",
      )}
      aria-label={`Week ${week.index}`}
      data-testid="plan-week"
      data-current={week.is_current || undefined}
    >
      <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <div className="flex flex-wrap items-baseline gap-2">
          <h3 className="font-semibold">Week {week.index}</h3>
          <Badge variant="outline">{PHASE_LABELS[week.phase]}</Badge>
          <span className="text-xs text-muted-foreground">
            {fmtShortDate(week.start_date)} – {fmtShortDate(week.end_date)}
          </span>
          {week.is_current && <Badge>This week</Badge>}
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs tabular-nums text-muted-foreground">
            {(past || week.is_current) && week.actual_km > 0
              ? `${week.actual_km.toFixed(1)} of `
              : ""}
            {week.planned_km.toFixed(1)} km
          </span>
          {!past && week.workouts.length > 0 && (
            <GarminDownload
              planId={planId}
              week={week.index}
              label="Garmin"
              fallbackName={`week-${week.index}.zip`}
              className="h-7 px-2 text-xs"
            />
          )}
        </div>
      </header>
      {week.focus && (
        <p className="text-sm text-muted-foreground">{week.focus}</p>
      )}
      <div className="grid grid-cols-1 gap-1.5 md:grid-cols-7">
        {byDay.map((workouts, i) => (
          <div
            key={DAYS[i].value}
            className={cn(
              "flex flex-col gap-1 md:min-h-16",
              !workouts.length && "hidden md:flex",
            )}
          >
            <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
              {DAYS[i].short}
            </span>
            {workouts.map((w) => (
              <WorkoutCard
                key={`${w.date}-${w.title}`}
                workout={w}
                onOpen={() => onOpen(w)}
              />
            ))}
          </div>
        ))}
      </div>
      {!!week.extra_activities?.length && (
        <p className="text-xs text-muted-foreground">
          Also ran:{" "}
          {week.extra_activities.map((a, i) => (
            <span key={a.id}>
              {i > 0 && ", "}
              <Link
                to="/activities/$activityId"
                params={{ activityId: a.id }}
                className="underline-offset-2 hover:underline"
              >
                {a.name} ({fmtKm(a.distance_m, 1)} km)
              </Link>
            </span>
          ))}
        </p>
      )}
    </section>
  )
}

export function PlanCalendar({
  planId,
  weeks,
}: {
  planId: string
  weeks: PlanWeekView[]
}) {
  const [open, setOpen] = useState<PlanWorkoutView | null>(null)
  const [showPast, setShowPast] = useState(false)
  // Weeks before the current one fold away (all shown before the start
  // and after the race)
  const firstShown = Math.max(
    weeks.findIndex((w) => w.is_current),
    0,
  )
  const past = weeks.slice(0, firstShown)
  const shown = showPast ? weeks : weeks.slice(firstShown)
  return (
    <div className="flex flex-col gap-3" data-testid="plan-calendar">
      {past.length > 0 && (
        <Button
          variant="ghost"
          size="sm"
          className="self-start"
          onClick={() => setShowPast((v) => !v)}
          aria-expanded={showPast}
        >
          <ChevronDown
            className={cn(
              "size-4 transition-transform",
              showPast && "rotate-180",
            )}
          />
          {showPast
            ? "Hide past weeks"
            : `Show ${past.length} past ${past.length === 1 ? "week" : "weeks"}`}
        </Button>
      )}
      {shown.map((w) => (
        <Week key={w.index} planId={planId} week={w} onOpen={setOpen} />
      ))}
      <WorkoutDialog
        planId={planId}
        workout={open}
        onClose={() => setOpen(null)}
      />
    </div>
  )
}

function today(): string {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`
}
