import { fmtDuration, fmtHours, fmtNum } from "@/lib/format"

export const GOAL_TYPES = [
  "distance",
  "duration",
  "activities",
  "elevation",
  "race_time",
] as const
export type GoalType = (typeof GOAL_TYPES)[number]
export const PERIODS = ["week", "month", "year", "custom"] as const
export type Period = (typeof PERIODS)[number]

export const GOAL_TYPE_LABELS: Record<GoalType, string> = {
  distance: "Distance",
  duration: "Time on feet",
  activities: "Number of runs",
  elevation: "Elevation gain",
  race_time: "Race time",
}

export const PERIOD_LABELS: Record<Period, string> = {
  week: "Weekly",
  month: "Monthly",
  year: "Yearly",
  custom: "Custom dates",
}

export const RACE_OPTIONS = [
  { value: 1609.344, label: "1 mile" },
  { value: 5000, label: "5 km" },
  { value: 10000, label: "10 km" },
  { value: 21097.5, label: "Half marathon" },
  { value: 42195, label: "Marathon" },
]

/** Format a goal value (SI units) for humans. */
export function fmtGoalValue(type: string, v?: number | null): string {
  if (v == null) return "--"
  switch (type) {
    case "distance":
      return `${fmtNum(v / 1000, v < 100000 ? 1 : 0)} km`
    case "duration":
      return fmtHours(v)
    case "elevation":
      return `${fmtNum(v)} m`
    case "race_time":
      return fmtDuration(v)
    default:
      return `${fmtNum(v)} run${v === 1 ? "" : "s"}`
  }
}

/** Input unit hint for the target field. */
export function targetUnit(type: GoalType): string {
  switch (type) {
    case "distance":
      return "km"
    case "duration":
      return "hours"
    case "elevation":
      return "m"
    case "race_time":
      return "h:mm:ss"
    default:
      return "runs"
  }
}
