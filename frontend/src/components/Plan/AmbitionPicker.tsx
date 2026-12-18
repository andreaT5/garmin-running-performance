import { useId } from "react"

import { AMBITIONS, type Ambition } from "@/lib/plans"
import { cn } from "@/lib/utils"

/** Steady, balanced or ambitious: a choice of three, with what each means. */
export function AmbitionPicker({
  value,
  onChange,
  labelledBy,
}: {
  value: Ambition
  onChange: (v: Ambition) => void
  labelledBy?: string
}) {
  const name = useId()
  return (
    <div className="flex flex-col gap-2">
      <div
        role="radiogroup"
        aria-labelledby={labelledBy}
        aria-label={labelledBy ? undefined : "How hard"}
        className="grid gap-2 sm:grid-cols-3"
      >
        {AMBITIONS.map((a) => {
          const on = a.value === value
          return (
            <label
              key={a.value}
              className={cn(
                "flex cursor-pointer flex-col gap-1 rounded-lg border p-3 transition-colors hover:bg-accent has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring",
                on && "border-primary bg-primary/5 ring-1 ring-primary",
              )}
            >
              <input
                type="radio"
                name={name}
                value={a.value}
                checked={on}
                onChange={() => onChange(a.value)}
                className="sr-only"
              />
              <span className="text-sm font-medium">{a.label}</span>
              <span className="text-xs text-muted-foreground">{a.hint}</span>
            </label>
          )
        })}
      </div>
      <p className="text-xs text-muted-foreground">
        If you already run every week, Balanced and Ambitious skip the base
        phase and start with quality sessions. Whatever you pick, no run is more
        than 10% longer than your longest of the previous 30 days.
      </p>
    </div>
  )
}
