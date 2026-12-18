import { Check, Flag } from "lucide-react"
import { Fragment, useState } from "react"

import type { PlanWeekView, PlanWorkoutView } from "@/client"
import { WorkoutDialog } from "@/components/Plan/PlanCalendar"
import { partnerText, usePartnerName } from "@/components/Plan/partner"
import {
  addDays,
  DAYS,
  isoDay,
  PHASE_LABELS,
  WORKOUT_BLOCKS,
  WORKOUT_LABELS,
  workoutKm,
  workoutSize,
} from "@/lib/plans"
import { cn } from "@/lib/utils"

const MONTH = new Intl.DateTimeFormat(undefined, {
  month: "long",
  year: "numeric",
})
const SHORT_MONTH = new Intl.DateTimeFormat(undefined, { month: "short" })

function parse(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number)
  return new Date(y, m - 1, d)
}

const STATUS_TEXT: Record<PlanWorkoutView["status"], string> = {
  done: "done",
  missed: "missed",
  today: "today",
  upcoming: "planned",
}

const COLUMNS =
  "grid-cols-[2rem_repeat(7,minmax(0,1fr))_2rem] sm:grid-cols-[5.5rem_repeat(7,minmax(0,1fr))_6.5rem]"

function Block({
  workout,
  scale,
  onOpen,
}: {
  workout: PlanWorkoutView
  scale: number
  onOpen: () => void
}) {
  const km = workoutKm(workout)
  const partner = partnerText(usePartnerName(), workout.partner_status)
  // Height shows the distance: a third of the cell at least, full for the longest
  const share = 0.35 + 0.65 * Math.min(km / scale, 1)
  const size = workoutSize(workout)
  return (
    <button
      type="button"
      onClick={onOpen}
      data-testid="plan-block"
      data-type={workout.type}
      data-status={workout.status}
      title={`${workout.title}${size ? ` · ${size}` : ""}`}
      aria-label={`${workout.title}, ${size || WORKOUT_LABELS[workout.type]}, ${STATUS_TEXT[workout.status]}${partner ? `; ${partner}` : ""}`}
      style={{ height: `calc((100% - 0.875rem) * ${share.toFixed(3)})` }}
      className={cn(
        "absolute inset-x-0.5 bottom-0.5 flex items-end gap-1 overflow-hidden rounded-[4px] border-l-2 px-0.5 pb-1 text-left sm:border-l-[3px] sm:px-1 leading-none transition-[filter] hover:brightness-95 focus-visible:outline-2 focus-visible:outline-ring dark:hover:brightness-125",
        WORKOUT_BLOCKS[workout.type],
        workout.status === "missed" && "opacity-40",
      )}
    >
      {workout.type === "race" && (
        <Flag className="hidden size-3 shrink-0 sm:block" aria-hidden />
      )}
      {partner && (
        <span
          aria-hidden
          data-testid="partner-mark"
          className={cn(
            "absolute top-0.5 right-0.5 size-2 rounded-full border border-emerald-600",
            workout.partner_status === "done"
              ? "bg-emerald-500"
              : "bg-background",
          )}
        />
      )}
      <span
        className={cn(
          "text-[11px] font-semibold tabular-nums sm:text-xs",
          workout.status === "missed" && "line-through",
        )}
      >
        {workout.distance_km
          ? +workout.distance_km.toFixed(1)
          : workout.duration_min
            ? `${Math.round(workout.duration_min)}'`
            : ""}
      </span>
      <span className="hidden min-w-0 truncate text-[10px] text-muted-foreground lg:block">
        {WORKOUT_LABELS[workout.type]}
      </span>
    </button>
  )
}

function WeekTotal({ week, scale }: { week: PlanWeekView; scale: number }) {
  const started = week.is_current || week.end_date < isoDay()
  const planned = week.planned_km
  const actual = started ? week.actual_km : 0
  return (
    <div className="flex flex-col justify-center gap-1 pl-1 text-right sm:pl-2 sm:text-left">
      <span className="text-[11px] tabular-nums sm:text-xs">
        {started && actual > 0 && (
          <span className="hidden sm:inline">{actual.toFixed(0)} / </span>
        )}
        {planned.toFixed(0)}
        <span className="hidden text-muted-foreground sm:inline"> km</span>
      </span>
      <div
        className="relative hidden h-1.5 rounded-full bg-muted sm:block"
        aria-hidden
      >
        <div
          className="absolute inset-y-0 left-0 rounded-full bg-foreground/25"
          style={{ width: `${(planned / scale) * 100}%` }}
        />
        {actual > 0 && (
          <div
            className="absolute inset-y-0 left-0 rounded-full bg-emerald-600"
            style={{ width: `${(Math.min(actual, scale) / scale) * 100}%` }}
          />
        )}
      </div>
    </div>
  )
}

/** The whole plan at a glance: one row a week, a block a workout. */
export function PlanBlocks({
  planId,
  weeks,
  startDate,
  raceDate,
}: {
  planId: string
  weeks: PlanWeekView[]
  startDate: string
  raceDate: string
}) {
  const [open, setOpen] = useState<PlanWorkoutView | null>(null)
  const partnerName = usePartnerName()
  const today = isoDay()
  const longest = Math.max(
    1,
    ...weeks.flatMap((w) =>
      w.workouts.filter((x) => x.type !== "race").map(workoutKm),
    ),
  )
  const biggestWeek = Math.max(
    1,
    ...weeks.map((w) => Math.max(w.planned_km, w.actual_km)),
  )
  let month = ""
  return (
    <div className="flex flex-col gap-3" data-testid="plan-blocks">
      <div
        className={cn("grid gap-x-0.5 gap-y-1 sm:gap-x-1.5", COLUMNS)}
        role="presentation"
      >
        <span />
        {DAYS.map((d) => (
          <span
            key={d.value}
            className="pb-1 text-center text-[11px] font-medium uppercase tracking-wide text-muted-foreground"
          >
            <span className="sm:hidden">{d.short.slice(0, 1)}</span>
            <span className="hidden sm:inline">{d.short}</span>
          </span>
        ))}
        <span className="pb-1 pl-1 text-right text-[11px] font-medium uppercase tracking-wide text-muted-foreground sm:pl-2 sm:text-left">
          Km
        </span>
        {weeks.map((week) => {
          const label = MONTH.format(parse(week.start_date))
          const newMonth = label !== month
          month = label
          const days = DAYS.map((_, i) => addDays(week.start_date, i))
          return (
            <Fragment key={week.index}>
              {newMonth && (
                <h4 className="col-span-full pt-2 text-xs font-semibold capitalize text-muted-foreground first:pt-0">
                  {label}
                </h4>
              )}
              <div
                className={cn(
                  "flex flex-col justify-center rounded-md px-1 sm:px-2",
                  week.is_current && "bg-primary/10",
                )}
                data-testid="plan-block-week"
                data-current={week.is_current || undefined}
              >
                <span className="text-xs font-semibold">
                  <span className="sm:hidden">W</span>
                  <span className="hidden sm:inline">Week </span>
                  {week.index}
                </span>
                <span className="hidden truncate text-[11px] text-muted-foreground sm:block">
                  {PHASE_LABELS[week.phase]}
                </span>
              </div>
              {days.map((day) => {
                const inPlan = day >= startDate && day <= raceDate
                const workouts = week.workouts.filter((w) => w.date === day)
                const date = parse(day)
                return (
                  <div
                    key={day}
                    className={cn(
                      "relative h-14 rounded-md sm:h-16",
                      inPlan ? "bg-muted/50" : "bg-muted/15",
                      day === today && "ring-2 ring-primary/60",
                    )}
                    data-date={day}
                  >
                    <span
                      className={cn(
                        "absolute left-1 top-0.5 text-[10px] leading-none tabular-nums",
                        day === today
                          ? "font-semibold text-primary"
                          : "text-muted-foreground",
                      )}
                    >
                      {date.getDate()}
                      {date.getDate() === 1 && (
                        <span className="hidden sm:inline">
                          {" "}
                          {SHORT_MONTH.format(date)}
                        </span>
                      )}
                    </span>
                    {workouts.some((w) => w.status === "done") && (
                      <Check
                        className="absolute right-0.5 top-0.5 size-3 text-emerald-600 dark:text-emerald-400"
                        aria-label="Done"
                      />
                    )}
                    {workouts.map((w) => (
                      <Block
                        key={`${w.date}-${w.title}`}
                        workout={w}
                        scale={longest}
                        onOpen={() => setOpen(w)}
                      />
                    ))}
                  </div>
                )
              })}
              <WeekTotal week={week} scale={biggestWeek} />
            </Fragment>
          )
        })}
      </div>
      <ul
        className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground"
        aria-label="Legend"
      >
        {(Object.keys(WORKOUT_LABELS) as PlanWorkoutView["type"][]).map((t) => (
          <li key={t} className="flex items-center gap-1.5">
            <span
              className={cn(
                "inline-block size-3 rounded-[3px] border-l-[3px]",
                WORKOUT_BLOCKS[t],
              )}
            />
            {WORKOUT_LABELS[t]}
          </li>
        ))}
        <li>Block height: distance</li>
        <li className="flex items-center gap-1">
          <Check className="size-3 text-emerald-600" aria-hidden /> done
        </li>
        {partnerName && (
          <li className="flex items-center gap-1">
            <span className="inline-block size-2 rounded-full border border-emerald-600 bg-emerald-500" />
            {partnerName} ran it
            <span className="ml-1 inline-block size-2 rounded-full border border-emerald-600 bg-background" />
            missed
          </li>
        )}
      </ul>
      <WorkoutDialog
        planId={planId}
        workout={open}
        onClose={() => setOpen(null)}
      />
    </div>
  )
}
