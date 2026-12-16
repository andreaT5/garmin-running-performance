import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  Info,
  Lightbulb,
} from "lucide-react"

import type { Insight } from "@/client"
import { cn } from "@/lib/utils"

const SEVERITY = {
  critical: {
    icon: AlertOctagon,
    label: "Critical",
    color: "#dc3c3d",
  },
  warning: {
    icon: AlertTriangle,
    label: "Attention",
    color: "#fbb315",
  },
  positive: {
    icon: CheckCircle2,
    label: "Good",
    color: "#0aac23",
  },
  info: { icon: Info, label: "Info", color: "#8c8c8c" },
} as const

export function InsightsList({
  insights,
  empty = "No insights yet — upload more activities to unlock coaching feedback.",
  compact = false,
}: {
  insights: Insight[]
  empty?: string
  compact?: boolean
}) {
  if (!insights.length) {
    return <p className="text-sm text-muted-foreground">{empty}</p>
  }
  return (
    <ul className={cn("grid gap-3", !compact && "md:grid-cols-2")}>
      {insights.map((i) => {
        const sev = SEVERITY[i.severity]
        const Icon = sev.icon
        return (
          <li
            key={i.code}
            className="relative flex gap-3 overflow-hidden rounded-lg border bg-card p-3 pl-4"
          >
            <span
              aria-hidden
              className="absolute inset-y-0 left-0 w-1"
              style={{ background: sev.color }}
            />
            <Icon
              className="mt-0.5 size-4 shrink-0"
              style={{ color: sev.color }}
              aria-hidden
            />
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-sm font-semibold leading-tight">{i.title}</p>
                <span className="rounded-full border px-1.5 py-px text-[10px] uppercase tracking-wide text-muted-foreground">
                  {sev.label} · {i.category}
                </span>
              </div>
              <p className="text-sm text-muted-foreground">{i.message}</p>
              {i.recommendation && (
                <p className="flex gap-1.5 text-sm">
                  <Lightbulb
                    className="mt-0.5 size-3.5 shrink-0 text-muted-foreground"
                    aria-hidden
                  />
                  <span>{i.recommendation}</span>
                </p>
              )}
            </div>
          </li>
        )
      })}
    </ul>
  )
}
