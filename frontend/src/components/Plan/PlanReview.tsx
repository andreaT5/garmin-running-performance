import {
  ArrowRight,
  CalendarCheck,
  ClipboardCheck,
  Minus,
  Plus,
  RefreshCw,
  TriangleAlert,
} from "lucide-react"
import { useState } from "react"

import type { PlanChange, PlanDetail, PlanProposal } from "@/client"
import { Markdown } from "@/components/Coach/Markdown"
import { AmbitionPicker } from "@/components/Plan/AmbitionPicker"
import { DayPicker } from "@/components/Plan/DayPicker"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import { fmtShortDate } from "@/lib/format"
import { type Ambition, DAYS, workoutSize } from "@/lib/plans"

/** Ask for the weekly review, with an optional note on how it went. */
export function ReviewPrompt({
  plan,
  busy,
  disabled,
  onReview,
}: {
  plan: PlanDetail
  busy: boolean
  disabled: boolean
  onReview: (note: string | null) => void
}) {
  const [note, setNote] = useState("")
  const due = plan.review_due_week
  return (
    <Card
      className={due ? "border-primary/50" : undefined}
      data-testid="review-prompt"
    >
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <CalendarCheck className="size-4 text-primary" />
          {due
            ? `Week of ${fmtShortDate(due)} is done: time for the weekly review`
            : "Weekly review"}
        </CardTitle>
        <CardDescription>
          The AI compares what you ran with the plan and proposes changes to the
          coming weeks. Nothing changes until you accept.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="grid gap-1.5">
          <Label htmlFor="review-note">How did it feel? (optional)</Label>
          <Textarea
            id="review-note"
            placeholder="Legs heavy on Thursday, slight calf pain after the long run, busy week ahead…"
            value={note}
            maxLength={1000}
            onChange={(e) => setNote(e.target.value)}
          />
        </div>
        <LoadingButton
          className="self-start"
          loading={busy}
          disabled={disabled}
          onClick={() => onReview(note.trim() || null)}
        >
          <ClipboardCheck className="size-4" /> Review my week
        </LoadingButton>
      </CardContent>
    </Card>
  )
}

const KIND_ICON = {
  added: <Plus className="size-3.5 text-emerald-600" aria-label="Added" />,
  removed: <Minus className="size-3.5 text-destructive" aria-label="Removed" />,
  changed: (
    <ArrowRight className="size-3.5 text-amber-600" aria-label="Changed" />
  ),
}

function workoutLabel(w: PlanChange["before"]): string {
  if (!w) return ""
  const size = workoutSize(w)
  // Titles often carry the distance already ("Long run 14 km")
  return size && !w.title.includes(size) ? `${w.title} (${size})` : w.title
}

function ChangeRow({ change }: { change: PlanChange }) {
  return (
    <li className="flex items-start gap-2 text-sm">
      <span className="mt-0.5">{KIND_ICON[change.kind]}</span>
      <span className="w-20 shrink-0 text-muted-foreground tabular-nums">
        {fmtShortDate(change.date)}
      </span>
      <span>
        {change.kind === "added" && workoutLabel(change.after)}
        {change.kind === "removed" && (
          <span className="line-through">{workoutLabel(change.before)}</span>
        )}
        {change.kind === "changed" && (
          <>
            <span className="text-muted-foreground line-through">
              {workoutLabel(change.before)}
            </span>{" "}
            → {workoutLabel(change.after)}
          </>
        )}
      </span>
    </li>
  )
}

/** A review the athlete has not answered yet: assessment, diff, decision. */
export function ProposalCard({
  proposal,
  partnerName = null,
  busy,
  onAccept,
  onReject,
}: {
  proposal: PlanProposal
  partnerName?: string | null
  busy: boolean
  onAccept: () => void
  onReject: () => void
}) {
  const waiting = proposal.approved_by_me && proposal.waiting_for
  return (
    <Card className="border-primary/60" data-testid="plan-proposal">
      <CardHeader>
        <CardTitle className="text-base">Proposed changes</CardTitle>
        <CardDescription>
          {proposal.review_week_start
            ? `From the review of the week of ${fmtShortDate(proposal.review_week_start)}.`
            : "From your latest request."}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <Markdown>{proposal.summary}</Markdown>
        {proposal.diff.length > 0 ? (
          <ul
            className="flex flex-col gap-1.5"
            aria-label="Changes to the calendar"
          >
            {proposal.diff.map((c) => (
              <ChangeRow
                key={`${c.date}-${c.kind}-${workoutLabel(c.before ?? c.after)}`}
                change={c}
              />
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">
            No changes to the calendar: keep going as planned.
          </p>
        )}
        {proposal.warnings.length > 0 && (
          <ul className="flex flex-col gap-1 rounded-md bg-amber-500/10 p-3 text-xs">
            {proposal.warnings.map((w) => (
              <li key={w} className="flex gap-1.5">
                <TriangleAlert className="mt-0.5 size-3.5 shrink-0 text-amber-600" />
                {w}
              </li>
            ))}
          </ul>
        )}
        {waiting ? (
          <p className="text-sm" data-testid="proposal-waiting">
            You accepted these changes. They apply when {proposal.waiting_for}{" "}
            accepts them too.
          </p>
        ) : (
          proposal.approved_by_partner &&
          partnerName && (
            <p className="text-sm" data-testid="proposal-partner-accepted">
              {partnerName} accepted these changes: they apply when you accept
              them too.
            </p>
          )
        )}
        <div className="flex flex-wrap gap-2">
          {!waiting && (
            <LoadingButton loading={busy} onClick={onAccept}>
              Accept changes
            </LoadingButton>
          )}
          <Button variant="outline" disabled={busy} onClick={onReject}>
            Keep the current plan
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

/** Change the running days or notes and rebuild the rest of the plan. */
export function RegenerateDialog({
  plan,
  disabled,
  onRegenerate,
}: {
  plan: PlanDetail
  disabled: boolean
  onRegenerate: (body: {
    run_days: number[]
    long_run_day: number | null
    ambition: Ambition
    notes: string | null
  }) => void
}) {
  const [open, setOpen] = useState(false)
  const [days, setDays] = useState(plan.run_days)
  const [longDay, setLongDay] = useState<number | null>(
    plan.long_run_day ?? null,
  )
  const [notes, setNotes] = useState(plan.notes ?? "")
  const [ambition, setAmbition] = useState<Ambition>(
    plan.ambition ?? "balanced",
  )
  const long = longDay !== null && days.includes(longDay) ? longDay : null
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        setOpen(v)
        if (v) {
          setDays(plan.run_days)
          setLongDay(plan.long_run_day ?? null)
          setNotes(plan.notes ?? "")
          setAmbition(plan.ambition ?? "balanced")
        }
      }}
    >
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" disabled={disabled}>
          <RefreshCw className="size-4" /> Change days or pace
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Rebuild the rest of the plan</DialogTitle>
          <DialogDescription>
            Days already past stay as they are; the coming weeks are rebuilt
            around your new availability and pace, keeping the same race.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          <DayPicker value={days} onChange={setDays} />
          <div className="grid gap-1.5">
            <Label htmlFor="regen-long">Long run on</Label>
            <Select
              value={long === null ? "" : String(long)}
              onValueChange={(v) => setLongDay(Number(v))}
            >
              <SelectTrigger id="regen-long" className="w-full">
                <SelectValue placeholder="Any day" />
              </SelectTrigger>
              <SelectContent>
                {days.map((d) => (
                  <SelectItem key={d} value={String(d)}>
                    {DAYS[d].long}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="grid gap-1.5">
            <Label id="regen-ambition">How hard</Label>
            <AmbitionPicker
              value={ambition}
              onChange={setAmbition}
              labelledBy="regen-ambition"
            />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="regen-notes">Notes for the coach</Label>
            <Textarea
              id="regen-notes"
              value={notes}
              maxLength={1000}
              onChange={(e) => setNotes(e.target.value)}
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button
            disabled={days.length < 2}
            onClick={() => {
              setOpen(false)
              onRegenerate({
                run_days: days,
                long_run_day: long,
                ambition,
                notes: notes.trim() || null,
              })
            }}
          >
            Rebuild plan
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
