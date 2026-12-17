import { DAYS } from "@/lib/plans"
import { cn } from "@/lib/utils"

/** Toggle chips for the running days (Monday = 0). */
export function DayPicker({
  value,
  onChange,
}: {
  value: number[]
  onChange: (days: number[]) => void
}) {
  const toggle = (day: number) =>
    onChange(
      value.includes(day)
        ? value.filter((d) => d !== day)
        : [...value, day].sort((a, b) => a - b),
    )
  return (
    <div className="flex flex-col gap-1.5">
      <fieldset
        className="flex flex-wrap gap-2"
        aria-label="Running days"
        data-testid="day-picker"
      >
        {DAYS.map((d) => {
          const on = value.includes(d.value)
          return (
            <button
              key={d.value}
              type="button"
              aria-pressed={on}
              aria-label={d.long}
              onClick={() => toggle(d.value)}
              className={cn(
                "h-9 min-w-12 rounded-full border px-3 text-sm font-medium transition-colors",
                on
                  ? "border-primary bg-primary text-primary-foreground"
                  : "hover:bg-accent",
              )}
            >
              {d.short}
            </button>
          )
        })}
      </fieldset>
      <p className="text-xs text-muted-foreground">
        {value.length} {value.length === 1 ? "day" : "days"} a week
        {value.length < 2 ? " · choose at least 2" : ""}
        {value.length === 7 ? " · one of them will be very easy" : ""}
      </p>
    </div>
  )
}
