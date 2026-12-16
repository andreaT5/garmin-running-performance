import { useChartPalette } from "@/components/charts/palette"
import { WORKOUT_LABELS } from "@/lib/format"

/** Workout type chip: fixed categorical colour per type + text label. */
export function WorkoutBadge({ type }: { type: string }) {
  const p = useChartPalette()
  const color = p.workout[type] ?? p.axis
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium text-foreground">
      <span
        aria-hidden
        className="size-2 rounded-full"
        style={{ background: color }}
      />
      {WORKOUT_LABELS[type] ?? type}
    </span>
  )
}
