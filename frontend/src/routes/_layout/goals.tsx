import { useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute } from "@tanstack/react-router"
import { Target } from "lucide-react"

import { useChartPalette } from "@/components/charts/palette"
import { GoalCard } from "@/components/Goals/GoalCard"
import { GoalDialog } from "@/components/Goals/GoalDialog"
import { Skeleton } from "@/components/ui/skeleton"
import { goalsQuery } from "@/hooks/queries"

export const Route = createFileRoute("/_layout/goals")({
  component: GoalsPage,
  head: () => ({ meta: [{ title: "Goals - Running Performance" }] }),
})

function GoalsPage() {
  const palette = useChartPalette()
  const qc = useQueryClient()
  const { data, isLoading } = useQuery(goalsQuery())
  const refresh = () => qc.invalidateQueries({ queryKey: ["goals"] })
  const active = data?.data.filter((g) => g.is_active) ?? []
  const paused = data?.data.filter((g) => !g.is_active) ?? []

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Goals</h1>
          <p className="text-muted-foreground">
            Weekly / monthly / yearly volume targets and race-time goals. The
            tick on each bar shows where you should be today.
          </p>
        </div>
        <GoalDialog onSaved={refresh} />
      </div>
      {isLoading ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-52" />
          ))}
        </div>
      ) : !data?.count ? (
        <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed py-16 text-center">
          <Target className="size-10 text-muted-foreground" />
          <div>
            <p className="font-semibold">No goals yet</p>
            <p className="text-sm text-muted-foreground">
              Set a weekly distance, a yearly target or a race time to chase.
            </p>
          </div>
          <GoalDialog onSaved={refresh} />
        </div>
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {active.map((g) => (
              <GoalCard
                key={g.id}
                goal={g}
                palette={palette}
                onChanged={refresh}
              />
            ))}
          </div>
          {paused.length > 0 && (
            <section className="flex flex-col gap-3">
              <h2 className="text-sm font-semibold text-muted-foreground">
                Paused
              </h2>
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                {paused.map((g) => (
                  <GoalCard
                    key={g.id}
                    goal={g}
                    palette={palette}
                    onChanged={refresh}
                  />
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  )
}
