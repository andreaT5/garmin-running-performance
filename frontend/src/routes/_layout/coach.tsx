import { useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import {
  Footprints,
  KeyRound,
  MessageSquarePlus,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react"
import { z } from "zod"

import { CoachService } from "@/client"
import { CoachChat } from "@/components/Coach/CoachChat"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { coachStatusQuery, coachThreadsQuery } from "@/hooks/queries"
import { fmtShortDate } from "@/lib/format"
import { cn } from "@/lib/utils"

const searchSchema = z.object({ thread: z.string().optional() })

export const Route = createFileRoute("/_layout/coach")({
  component: CoachPage,
  validateSearch: searchSchema,
  head: () => ({ meta: [{ title: "Coach - Running Performance" }] }),
})

function CoachPage() {
  const { data: status, isLoading } = useQuery(coachStatusQuery())

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          AI coach
        </h1>
        <p className="text-muted-foreground">
          A running coach that reads your runs, trends, records and goals before
          answering, and builds on the app's insights.
        </p>
      </div>
      {isLoading ? (
        <Skeleton className="h-96" />
      ) : status?.enabled ? (
        <CoachWorkspace />
      ) : (
        <CoachDisabled />
      )}
    </div>
  )
}

function CoachWorkspace() {
  const { thread } = Route.useSearch()
  const navigate = useNavigate({ from: Route.fullPath })
  const qc = useQueryClient()
  const { data: threads, isLoading } = useQuery(coachThreadsQuery())
  const select = (id?: string) =>
    navigate({ search: id ? { thread: id } : {}, replace: !id })

  const remove = async (id: string) => {
    await CoachService.deleteThread({ path: { id } })
    await qc.invalidateQueries({ queryKey: ["coach", "threads"] })
    if (id === thread) select()
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
      <aside className="flex flex-col gap-2" aria-label="Conversations">
        <Button
          variant="outline"
          className="justify-start"
          onClick={() => select()}
        >
          <MessageSquarePlus className="size-4" /> New conversation
        </Button>
        {isLoading ? (
          <Skeleton className="h-24" />
        ) : (
          <ul className="flex max-h-[60vh] flex-col gap-0.5 overflow-y-auto">
            {threads?.data.map((t) => (
              <li key={t.id} className="group relative">
                <button
                  type="button"
                  onClick={() => select(t.id)}
                  className={cn(
                    "flex w-full flex-col items-start rounded-md px-2.5 py-2 pr-8 text-left text-sm hover:bg-accent",
                    t.id === thread && "bg-accent",
                  )}
                  aria-current={t.id === thread ? "page" : undefined}
                >
                  <span className="line-clamp-2 font-medium">{t.title}</span>
                  <span className="flex items-center gap-1 text-xs text-muted-foreground">
                    {t.activity_id && <Footprints className="size-3" />}
                    {fmtShortDate(t.updated_at)}
                  </span>
                </button>
                <Button
                  variant="ghost"
                  size="icon"
                  className="absolute top-1.5 right-1 size-7 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                  aria-label={`Delete ${t.title}`}
                  onClick={() => void remove(t.id)}
                >
                  <Trash2 className="size-3.5" />
                </Button>
              </li>
            ))}
          </ul>
        )}
      </aside>
      <Card className="min-h-[60vh]">
        <CardContent className="flex h-full flex-col">
          {thread &&
            threads?.data.find((t) => t.id === thread)?.activity_id && (
              <Link
                to="/activities/$activityId"
                params={{
                  activityId: threads.data.find((t) => t.id === thread)
                    ?.activity_id as string,
                }}
                className="mb-3 flex items-center gap-1.5 text-xs text-primary underline-offset-2 hover:underline"
              >
                <Footprints className="size-3.5" /> Open the run
              </Link>
            )}
          <CoachChat
            threadId={thread ?? null}
            onThreadCreated={(id) => select(id)}
          />
        </CardContent>
      </Card>
    </div>
  )
}

function CoachDisabled() {
  return (
    <Card>
      <CardContent className="flex flex-col gap-4 py-2 text-sm">
        <div className="flex items-center gap-3">
          <div className="flex size-10 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <Sparkles className="size-5" />
          </div>
          <div>
            <p className="font-semibold">The AI coach is optional and off</p>
            <p className="text-muted-foreground">
              Everything else in the app works without it.
            </p>
          </div>
        </div>
        <ul className="grid gap-3 sm:grid-cols-2">
          <li className="flex gap-2 rounded-lg border p-3">
            <KeyRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
            <span>
              To enable it, the server administrator sets{" "}
              <code className="rounded bg-muted px-1">ANTHROPIC_API_KEY</code>{" "}
              (optionally{" "}
              <code className="rounded bg-muted px-1">COACH_MODEL</code>,{" "}
              <code className="rounded bg-muted px-1">COACH_EFFORT</code>,{" "}
              <code className="rounded bg-muted px-1">
                COACH_DAILY_MESSAGES
              </code>
              ) and restarts the backend.
            </span>
          </li>
          <li className="flex gap-2 rounded-lg border p-3">
            <ShieldCheck className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
            <span>
              The coach only sees your own training summaries through read-only
              tools, never your GPS tracks or other athletes.
            </span>
          </li>
        </ul>
      </CardContent>
    </Card>
  )
}
