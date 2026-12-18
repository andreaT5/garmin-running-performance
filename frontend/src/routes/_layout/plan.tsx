import { useQuery, useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import {
  Archive,
  CalendarDays,
  Ellipsis,
  Flag,
  Loader2,
  Timer,
  Trash2,
} from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { z } from "zod"

import {
  type PlanDetail,
  type PlanJobPublic,
  type PlanStatusPublic,
  PlansService,
} from "@/client"
import { Markdown } from "@/components/Coach/Markdown"
import { AiDisabled } from "@/components/Common/AiDisabled"
import { PlanBlocks } from "@/components/Plan/PlanBlocks"
import { PlanCalendar } from "@/components/Plan/PlanCalendar"
import { PlanCheck } from "@/components/Plan/PlanCheck"
import { Invitations, PartnerBar } from "@/components/Plan/PlanPartner"
import {
  ProposalCard,
  RegenerateDialog,
  ReviewPrompt,
} from "@/components/Plan/PlanReview"
import { PlanWizard } from "@/components/Plan/PlanWizard"
import { PartnerContext } from "@/components/Plan/partner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  planInvitationsQuery,
  planQuery,
  planStatusQuery,
  plansQuery,
} from "@/hooks/queries"
import useCustomToast from "@/hooks/useCustomToast"
import { fmtDate, fmtDuration, fmtKm, fmtShortDate, TZ } from "@/lib/format"
import {
  AMBITIONS,
  type PlanProgress,
  runPlanJob,
  STAGE_LABELS,
} from "@/lib/plans"

const searchSchema = z.object({ id: z.string().optional() })

export const Route = createFileRoute("/_layout/plan")({
  component: PlanPage,
  validateSearch: searchSchema,
  head: () => ({ meta: [{ title: "Training plan - Running Performance" }] }),
})

const START: PlanProgress = { stage: "reading", weeksDone: 0, weeksTotal: 0 }

/** Runs a plan job over SSE; the server keeps going if the page closes. */
function usePlanJob() {
  const qc = useQueryClient()
  const { showErrorToast } = useCustomToast()
  const [progress, setProgress] = useState<PlanProgress | null>(null)
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])

  const run = async (path: string, body: unknown): Promise<string | null> => {
    const ctrl = new AbortController()
    abort.current = ctrl
    setProgress(START)
    try {
      return await runPlanJob(
        path,
        body,
        { onProgress: (u) => setProgress((p) => ({ ...(p ?? START), ...u })) },
        ctrl.signal,
      )
    } catch (e) {
      if ((e as Error).name !== "AbortError")
        showErrorToast((e as Error).message)
      return null
    } finally {
      setProgress(null)
      abort.current = null
      await qc.invalidateQueries({ queryKey: ["plans"] })
    }
  }
  return { run, progress, busy: progress !== null }
}

function JobProgress({
  progress,
  kind,
}: {
  progress: Pick<PlanProgress, "stage" | "weeksDone" | "weeksTotal" | "attempt">
  kind: string
}) {
  const pct =
    progress.weeksTotal > 0
      ? Math.round((progress.weeksDone / progress.weeksTotal) * 100)
      : null
  return (
    <Card data-testid="plan-job" aria-live="polite">
      <CardContent className="flex flex-col gap-3">
        <div className="flex items-center gap-3">
          <Loader2 className="size-5 animate-spin text-primary" />
          <div>
            <p className="font-semibold">{kind}</p>
            <p className="text-sm text-muted-foreground" role="status">
              {STAGE_LABELS[progress.stage] ?? "Working"}
              {progress.stage === "designing" && progress.weeksTotal > 0
                ? ` · week ${progress.weeksDone} of ${progress.weeksTotal}`
                : ""}
              …
            </p>
          </div>
        </div>
        <div
          className="h-1.5 overflow-hidden rounded-full bg-muted"
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct ?? undefined}
        >
          <div
            className={
              pct === null
                ? "h-full w-1/3 animate-pulse rounded-full bg-primary/60"
                : "h-full rounded-full bg-primary transition-[width]"
            }
            style={pct === null ? undefined : { width: `${pct}%` }}
          />
        </div>
        <p className="text-xs text-muted-foreground">
          You can leave this page: the plan keeps being prepared and shows up
          here when it is ready.
        </p>
      </CardContent>
    </Card>
  )
}

const JOB_TITLES: Record<PlanJobPublic["kind"], string> = {
  create: "Building your plan",
  review: "Reviewing your week",
  regenerate: "Rebuilding your plan",
}

/** A job started earlier (another tab, or before a reload): poll it. */
function ResumedJob({ job }: { job: PlanJobPublic }) {
  const qc = useQueryClient()
  const { showErrorToast } = useCustomToast()
  const { data } = useQuery({
    queryKey: ["plans", "job", job.id],
    queryFn: async () =>
      (await PlansService.readJob({ path: { job_id: job.id } })).data,
    initialData: job,
    refetchInterval: (q) => (q.state.data?.status === "running" ? 2000 : false),
  })
  useEffect(() => {
    if (data.status === "running") return
    if (data.status === "error" && data.error) showErrorToast(data.error)
    void qc.invalidateQueries({ queryKey: ["plans"] })
  }, [data.status, data.error, qc, showErrorToast])
  return (
    <JobProgress
      kind={JOB_TITLES[data.kind]}
      progress={{
        stage: data.stage ?? "reading",
        weeksDone: data.weeks_done ?? 0,
        weeksTotal: data.weeks_total ?? 0,
      }}
    />
  )
}

function PlanPage() {
  const { id } = Route.useSearch()
  const navigate = useNavigate({ from: Route.fullPath })
  const { data: status, isLoading } = useQuery(planStatusQuery())
  const { data: plans } = useQuery(plansQuery())
  const { data: invites } = useQuery(planInvitationsQuery())
  const job = usePlanJob()
  const [joining, setJoining] = useState(false)

  const active = plans?.data.find((p) => p.status === "active")
  const selectedId = id ?? active?.id
  const archived = plans?.data.filter((p) => p.id !== selectedId) ?? []

  const create = async (body: unknown) => {
    const planId = await job.run("/plans/", body)
    if (planId) navigate({ search: {}, replace: true })
  }
  const join = async (planId: string) => {
    setJoining(true)
    const done = await job.run(`/plans/${planId}/partner/accept`, {})
    setJoining(false)
    if (done) navigate({ search: {}, replace: true })
  }

  let body: React.ReactNode
  if (isLoading || !plans) body = <Skeleton className="h-96" />
  else if (job.progress && (joining || !selectedId))
    body = (
      <JobProgress
        kind={joining ? "Building your shared plan" : "Building your plan"}
        progress={job.progress}
      />
    )
  else if (status?.running_job && !job.busy && !selectedId)
    body = <ResumedJob job={status.running_job} />
  else if (selectedId)
    body = (
      <PlanScreen
        id={selectedId}
        status={status}
        job={job}
        onDeleted={() => navigate({ search: {}, replace: true })}
      />
    )
  else if (!status?.enabled) body = <AiDisabled feature="AI training plans" />
  else body = <PlanWizard busy={job.busy} onSubmit={(b) => create(b)} />

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Training plan</h1>
          <p className="text-muted-foreground">
            A calendar built for your race by AI, checked against safe-training
            rules and adapted every week to what you actually ran.
          </p>
        </div>
        {selectedId && !active && status?.enabled && (
          <Button onClick={() => navigate({ search: {} })} variant="outline">
            <CalendarDays className="size-4" /> New plan
          </Button>
        )}
      </div>
      {!joining && (invites?.count ?? 0) > 0 && (
        <Invitations
          invitations={invites?.data ?? []}
          busy={job.busy}
          onAccept={(planId) => void join(planId)}
        />
      )}
      {body}
      {archived.length > 0 && (
        <section className="flex flex-col gap-2" aria-labelledby="other-plans">
          <h2 id="other-plans" className="text-sm font-semibold">
            {active && selectedId !== active.id ? "Plans" : "Past plans"}
          </h2>
          <ul className="flex flex-col gap-1">
            {archived.map((p) => (
              <li key={p.id}>
                <Link
                  to="/plan"
                  search={p.status === "active" ? {} : { id: p.id }}
                  className="flex flex-wrap items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-accent"
                >
                  <span className="font-medium">{p.title}</span>
                  <span className="text-muted-foreground">
                    {p.race_name} · {fmtDate(p.race_date)}
                  </span>
                  {p.status === "archived" && (
                    <Badge variant="outline">Archived</Badge>
                  )}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}

function daysUntil(isoDate: string): number {
  const [y, m, d] = isoDate.split("-").map(Number)
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  return Math.round((new Date(y, m - 1, d).getTime() - today.getTime()) / 864e5)
}

function Stat({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex flex-col">
      <span className="text-xs text-muted-foreground">{label}</span>
      <span className="font-semibold tabular-nums">{value}</span>
    </div>
  )
}

function PlanScreen({
  id,
  status,
  job,
  onDeleted,
}: {
  id: string
  status: PlanStatusPublic | undefined
  job: ReturnType<typeof usePlanJob>
  onDeleted: () => void
}) {
  const qc = useQueryClient()
  const { showErrorToast, showSuccessToast } = useCustomToast()
  const { data: plan, isLoading, isError } = useQuery(planQuery(id))
  const [deciding, setDeciding] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [kind, setKind] = useState("Reviewing your week")

  if (isLoading) return <Skeleton className="h-96" />
  if (isError || !plan)
    return (
      <p className="text-sm text-muted-foreground">
        This plan does not exist any more.{" "}
        <Link to="/plan" search={{}} className="text-primary underline">
          Back to your plan
        </Link>
      </p>
    )

  const isActive = plan.status === "active"
  const left = daysUntil(plan.race_date)
  const over = left < 0
  const aiReady = !!status?.enabled && isActive && !over
  const running = status?.running_job
  const busy = job.busy || !!running
  const refresh = () => qc.invalidateQueries({ queryKey: ["plans"] })

  const review = (note: string | null) => {
    setKind("Reviewing your week")
    void job.run(`/plans/${plan.id}/review`, { note })
  }
  const regenerate = (body: unknown) => {
    setKind("Rebuilding your plan")
    void job.run(`/plans/${plan.id}/regenerate`, body)
  }
  const decide = async (accept: boolean) => {
    if (!plan.proposal) return
    setDeciding(true)
    try {
      const path = { id: plan.id, revision_id: plan.proposal.id }
      if (accept) {
        const { data } = await PlansService.acceptRevision({
          path,
          query: { tz: TZ },
        })
        const waiting = data.proposal?.waiting_for
        showSuccessToast(
          waiting
            ? `Accepted: the changes apply when ${waiting} accepts them too`
            : "The plan was updated",
        )
      } else {
        await PlansService.rejectRevision({ path, query: { tz: TZ } })
      }
      await refresh()
    } catch (e) {
      showErrorToast((e as Error).message || "Could not save your choice")
    } finally {
      setDeciding(false)
    }
  }
  const archive = async () => {
    await PlansService.updatePlan({
      path: { id: plan.id },
      query: { tz: TZ },
      body: { status: isActive ? "archived" : "active" },
    }).catch((e: Error) => showErrorToast(e.message))
    await refresh()
  }
  const remove = async () => {
    setConfirmDelete(false)
    await PlansService.deletePlan({ path: { id: plan.id } })
    await refresh()
    onDeleted()
  }

  return (
    <div className="flex flex-col gap-4" data-testid="plan-screen">
      <Card>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex flex-col gap-1">
              <h2 className="flex flex-wrap items-center gap-2 text-xl font-semibold">
                {plan.title}
                <Badge variant="secondary" data-testid="plan-ambition">
                  {AMBITIONS.find((a) => a.value === plan.ambition)?.label ??
                    "Balanced"}
                </Badge>
                {!isActive && <Badge variant="outline">Archived</Badge>}
              </h2>
              <p className="flex items-center gap-1.5 text-sm text-muted-foreground">
                <Flag className="size-3.5" />
                {plan.race_name} · {fmtKm(plan.race_distance_m, 1)} km ·{" "}
                {fmtDate(plan.race_date)}
              </p>
            </div>
            <div className="flex items-center gap-2">
              <RegenerateDialog
                plan={plan}
                disabled={!aiReady || busy}
                onRegenerate={regenerate}
              />
              {plan.role === "owner" && (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label="Plan actions"
                    >
                      <Ellipsis className="size-4" />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem onSelect={() => void archive()}>
                      <Archive className="size-4" />
                      {isActive ? "Archive plan" : "Make active again"}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      variant="destructive"
                      onSelect={() => setConfirmDelete(true)}
                    >
                      <Trash2 className="size-4" /> Delete plan
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              )}
            </div>
          </div>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <Stat
              label={over ? "Race" : "Race in"}
              value={
                over
                  ? "Done"
                  : left === 0
                    ? "Today!"
                    : `${left} ${left === 1 ? "day" : "days"}`
              }
            />
            <Stat
              label="Target · predicted"
              value={
                <span className="flex items-center gap-1">
                  <Timer className="size-3.5 text-muted-foreground" />
                  {fmtDuration(plan.target_time_s)} ·{" "}
                  {fmtDuration(plan.predicted_time_s)}
                </span>
              }
            />
            <Stat
              label="Sessions done"
              value={`${plan.compliance.done_sessions} / ${plan.compliance.planned_sessions}`}
            />
            <Stat
              label="Km run / planned so far"
              value={`${plan.compliance.actual_km.toFixed(0)} / ${plan.compliance.planned_km.toFixed(0)}`}
            />
          </div>
          {(isActive || plan.partner) && (
            <PartnerBar plan={plan} disabled={!aiReady || busy} />
          )}
        </CardContent>
      </Card>

      {job.progress ? (
        <JobProgress kind={kind} progress={job.progress} />
      ) : running ? (
        <ResumedJob job={running} />
      ) : plan.proposal ? (
        <ProposalCard
          proposal={plan.proposal}
          partnerName={plan.partner?.name ?? null}
          busy={deciding}
          onAccept={() => void decide(true)}
          onReject={() => void decide(false)}
        />
      ) : aiReady ? (
        <ReviewPrompt
          plan={plan}
          busy={false}
          disabled={busy}
          onReview={review}
        />
      ) : null}

      <PartnerContext.Provider
        value={plan.partner?.status === "active" ? plan.partner.name : null}
      >
        <Tabs defaultValue="calendar">
          <TabsList>
            <TabsTrigger value="calendar">Calendar</TabsTrigger>
            <TabsTrigger value="weeks">Weeks</TabsTrigger>
            <TabsTrigger value="approach">Approach</TabsTrigger>
            <TabsTrigger value="history">History</TabsTrigger>
          </TabsList>
          <TabsContent value="calendar" className="pt-2">
            <PlanBlocks
              planId={plan.id}
              weeks={plan.weeks}
              startDate={plan.start_date}
              raceDate={plan.race_date}
            />
          </TabsContent>
          <TabsContent value="weeks" className="pt-2">
            <PlanCalendar planId={plan.id} weeks={plan.weeks} />
          </TabsContent>
          <TabsContent value="approach" className="flex flex-col gap-4 pt-2">
            <PlanCheck plan={plan} />
            <Card>
              <CardContent className="flex flex-col gap-3">
                <Markdown>{plan.summary}</Markdown>
                {plan.active_revision.warnings.length > 0 && (
                  <p className="text-xs text-muted-foreground">
                    Safety checks still flagged:{" "}
                    {plan.active_revision.warnings.join(" · ")}
                  </p>
                )}
              </CardContent>
            </Card>
          </TabsContent>
          <TabsContent value="history" className="pt-2">
            <History plan={plan} />
          </TabsContent>
        </Tabs>
      </PartnerContext.Provider>

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Delete this plan?</DialogTitle>
            <DialogDescription>
              The calendar and its reviews are removed. Your runs and the race
              goal stay.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmDelete(false)}>
              Cancel
            </Button>
            <Button variant="destructive" onClick={() => void remove()}>
              Delete plan
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

const REVISION_KIND: Record<string, string> = {
  initial: "Created",
  review: "Weekly review",
  regenerate: "Rebuilt",
}

function History({ plan }: { plan: PlanDetail }) {
  return (
    <ol className="flex flex-col gap-2">
      {plan.history.map((r) => (
        <li key={r.id} className="rounded-lg border p-3 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">
              {REVISION_KIND[r.kind] ?? r.kind}
            </span>
            <span className="text-muted-foreground">
              {fmtShortDate(r.created_at)}
            </span>
            <Badge variant={r.status === "active" ? "default" : "outline"}>
              {r.status === "active"
                ? "Current"
                : r.status === "proposed"
                  ? "Waiting for you"
                  : r.status === "rejected"
                    ? "Declined"
                    : "Replaced"}
            </Badge>
          </div>
          {r.changes.length > 0 && (
            <ul className="mt-1.5 list-disc pl-5 text-muted-foreground">
              {r.changes.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          )}
          {r.athlete_note && (
            <p className="mt-1.5 text-xs text-muted-foreground">
              Your note: “{r.athlete_note}”
            </p>
          )}
        </li>
      ))}
    </ol>
  )
}
