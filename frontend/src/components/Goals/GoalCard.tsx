import { useMutation } from "@tanstack/react-query"
import type { EChartsCoreOption } from "echarts/core"
import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  MoreHorizontal,
  Pause,
  Play,
  Trash2,
  TrendingUp,
} from "lucide-react"
import { useMemo } from "react"

import { type GoalPublic, GoalsService } from "@/client"
import { EChart } from "@/components/charts/EChart"
import {
  type ChartPalette,
  FONT_FAMILY,
  tooltipHeader,
  tooltipRow,
  tooltipStyle,
} from "@/components/charts/palette"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import useCustomToast from "@/hooks/useCustomToast"
import { fmtDate, fmtShortDate } from "@/lib/format"
import { cn } from "@/lib/utils"
import { handleError } from "@/utils"
import {
  fmtGoalValue,
  GOAL_TYPE_LABELS,
  type GoalType,
  PERIOD_LABELS,
  type Period,
} from "./goalFormat"

export const GOAL_STATUS = {
  achieved: { label: "Achieved", icon: CheckCircle2, color: "#0aac23" },
  on_track: { label: "On track", icon: TrendingUp, color: "#0aac23" },
  behind: { label: "Behind", icon: AlertTriangle, color: "#fbb315" },
  at_risk: { label: "At risk", icon: AlertOctagon, color: "#dc3c3d" },
  no_data: { label: "No data", icon: CircleDashed, color: "#8c8c8c" },
} as const

export function GoalStatus({ status }: { status: keyof typeof GOAL_STATUS }) {
  const s = GOAL_STATUS[status]
  const Icon = s.icon
  return (
    <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium">
      <Icon className="size-3.5" style={{ color: s.color }} aria-hidden />
      {s.label}
    </span>
  )
}

/** Progress bar with a tick at the pro-rata expected value. */
export function GoalBar({ goal }: { goal: GoalPublic }) {
  const pr = goal.progress
  const isRace = goal.goal_type === "race_time"
  const pct = Math.max(0, Math.min(100, pr.pct))
  const expectedPct =
    !isRace && pr.expected_value != null
      ? Math.min(100, (pr.expected_value / pr.target_value) * 100)
      : null
  return (
    <div className="relative h-2.5 overflow-visible rounded-full bg-muted">
      <div
        className="h-full rounded-full transition-all"
        style={{ width: `${pct}%`, background: GOAL_STATUS[pr.status].color }}
      />
      {expectedPct != null && expectedPct < 100 && (
        <span
          className="absolute -top-1 h-4.5 w-0.5 rounded-full bg-foreground/70"
          style={{ left: `calc(${expectedPct}% - 1px)` }}
          title="Where you should be today"
        />
      )}
    </div>
  )
}

export function GoalCard({
  goal,
  palette,
  onChanged,
}: {
  goal: GoalPublic
  palette: ChartPalette
  onChanged: () => void
}) {
  const { showErrorToast, showSuccessToast } = useCustomToast()
  const pr = goal.progress
  const isRace = goal.goal_type === "race_time"
  const toggle = useMutation({
    mutationFn: () =>
      GoalsService.updateGoal({
        path: { id: goal.id },
        body: { is_active: !goal.is_active },
      }),
    onError: handleError.bind(showErrorToast),
    onSettled: onChanged,
  })
  const remove = useMutation({
    mutationFn: () => GoalsService.deleteGoal({ path: { id: goal.id } }),
    onSuccess: () => showSuccessToast("Goal deleted"),
    onError: handleError.bind(showErrorToast),
    onSettled: onChanged,
  })

  return (
    <div
      className={cn(
        "flex flex-col gap-3 rounded-xl border bg-card p-4",
        !goal.is_active && "opacity-60",
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate font-semibold">{goal.title}</p>
          <p className="text-xs text-muted-foreground">
            {GOAL_TYPE_LABELS[goal.goal_type as GoalType]} ·{" "}
            {goal.period === "custom"
              ? `${fmtDate(pr.period_start)} → ${fmtDate(pr.period_end)}`
              : `${PERIOD_LABELS[goal.period as Period]} · since ${fmtShortDate(pr.period_start)}`}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <GoalStatus status={pr.status} />
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="Goal actions">
                <MoreHorizontal className="size-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => toggle.mutate()}>
                {goal.is_active ? (
                  <Pause className="size-4" />
                ) : (
                  <Play className="size-4" />
                )}
                {goal.is_active ? "Pause" : "Resume"}
              </DropdownMenuItem>
              <DropdownMenuItem
                variant="destructive"
                onClick={() => remove.mutate()}
              >
                <Trash2 className="size-4" /> Delete
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      <div className="flex items-baseline justify-between gap-2">
        <span className="text-2xl font-semibold tabular-nums">
          {fmtGoalValue(goal.goal_type, pr.current_value)}
        </span>
        <span className="text-sm text-muted-foreground tabular-nums">
          {isRace ? "target" : "of"}{" "}
          {fmtGoalValue(goal.goal_type, pr.target_value)}
        </span>
      </div>
      <GoalBar goal={goal} />
      <div className="flex flex-wrap justify-between gap-2 text-xs text-muted-foreground tabular-nums">
        <span>{Math.round(pr.pct)}%</span>
        {!isRace && pr.projected_value != null && pr.status !== "achieved" && (
          <span>
            Projected {fmtGoalValue(goal.goal_type, pr.projected_value)}
          </span>
        )}
        {isRace && <span>Predicted from recent efforts</span>}
        <span>{pr.days_left} days left</span>
      </div>
      {pr.history.length > 1 && <GoalSpark goal={goal} palette={palette} />}
    </div>
  )
}

function GoalSpark({
  goal,
  palette: p,
}: {
  goal: GoalPublic
  palette: ChartPalette
}) {
  const pr = goal.progress
  const isRace = goal.goal_type === "race_time"
  const option = useMemo<EChartsCoreOption>(() => {
    const dates = pr.history.map((h) => h.date)
    const start = new Date(`${pr.period_start}T00:00:00`).getTime()
    const end = new Date(`${pr.period_end}T00:00:00`).getTime()
    const ideal = dates.map((d) => {
      if (isRace) return pr.target_value
      const t = new Date(`${d}T00:00:00`).getTime()
      return (
        ((t - start + 86400000) / (end - start + 86400000)) * pr.target_value
      )
    })
    return {
      animation: false,
      textStyle: { fontFamily: FONT_FAMILY },
      grid: { left: 4, right: 4, top: 6, bottom: 4 },
      xAxis: { type: "category", data: dates, show: false, boundaryGap: false },
      yAxis: {
        type: "value",
        show: false,
        scale: isRace,
        inverse: isRace,
        max: isRace
          ? undefined
          : Math.max(pr.target_value, ...pr.history.map((h) => h.value)),
      },
      tooltip: {
        trigger: "axis",
        ...tooltipStyle(p),
        formatter: (params: Array<{ dataIndex: number }>) => {
          const i = params[0]?.dataIndex ?? 0
          return (
            tooltipHeader(fmtDate(dates[i]), p) +
            tooltipRow(
              p.series[0],
              fmtGoalValue(goal.goal_type, pr.history[i]?.value),
              isRace ? "predicted" : "done",
              p,
            ) +
            tooltipRow(
              p.axis,
              fmtGoalValue(goal.goal_type, ideal[i]),
              isRace ? "target" : "on-pace",
              p,
            )
          )
        },
      },
      series: [
        {
          type: "line",
          data: ideal,
          showSymbol: false,
          lineStyle: { color: p.axis, width: 1.2, type: [4, 3] },
          itemStyle: { color: p.axis },
        },
        {
          type: "line",
          data: pr.history.map((h) => h.value),
          showSymbol: false,
          lineStyle: { color: p.series[0], width: 2 },
          itemStyle: { color: p.series[0] },
          areaStyle: isRace ? undefined : { color: p.series[0], opacity: 0.1 },
        },
      ],
    }
  }, [pr, p, goal.goal_type, isRace])
  return (
    <EChart
      option={option}
      style={{ height: 64 }}
      ariaLabel="Goal progress over time"
    />
  )
}
