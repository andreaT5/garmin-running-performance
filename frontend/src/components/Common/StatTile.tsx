import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react"

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"

export interface StatTileProps {
  label: string
  value: React.ReactNode
  unit?: string
  hint?: string
  /** Signed change; ``goodWhen`` decides the colour of the delta. */
  delta?: number | null
  deltaLabel?: string
  /** "neutral" = informative change, no good/bad colouring */
  goodWhen?: "up" | "down" | "neutral"
  accent?: string
  className?: string
  children?: React.ReactNode
}

export function StatTile({
  label,
  value,
  unit,
  hint,
  delta,
  deltaLabel,
  goodWhen = "up",
  accent,
  className,
  children,
}: StatTileProps) {
  const up = delta != null && delta > 0
  const down = delta != null && delta < 0
  const good = (up && goodWhen === "up") || (down && goodWhen === "down")
  const Icon = up ? ArrowUpRight : down ? ArrowDownRight : Minus
  const body = (
    <div
      className={cn(
        "flex min-w-0 flex-col gap-1 rounded-xl border bg-card p-4",
        className,
      )}
    >
      <span className="flex items-center gap-1.5 truncate text-xs font-medium text-muted-foreground">
        {accent && (
          <span
            aria-hidden
            className="inline-block h-0.5 w-3 rounded-full"
            style={{ background: accent }}
          />
        )}
        {label}
      </span>
      <span className="truncate text-2xl font-semibold tracking-tight">
        {value}
        {unit && (
          <span className="ml-1 text-sm font-normal text-muted-foreground">
            {unit}
          </span>
        )}
      </span>
      {delta != null && deltaLabel && (
        <span
          className={cn(
            "flex items-center gap-1 text-xs tabular-nums",
            (delta === 0 || goodWhen === "neutral") && "text-muted-foreground",
            delta !== 0 &&
              goodWhen !== "neutral" &&
              good &&
              "text-emerald-700 dark:text-emerald-400",
            delta !== 0 &&
              goodWhen !== "neutral" &&
              !good &&
              "text-amber-700 dark:text-amber-400",
          )}
        >
          <Icon className="size-3.5" aria-hidden />
          {deltaLabel}
        </span>
      )}
      {children}
    </div>
  )
  if (!hint) return body
  return (
    <Tooltip>
      <TooltipTrigger asChild>{body}</TooltipTrigger>
      <TooltipContent className="max-w-xs">{hint}</TooltipContent>
    </Tooltip>
  )
}
