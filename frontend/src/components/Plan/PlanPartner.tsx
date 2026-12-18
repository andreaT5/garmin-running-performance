import { useQueryClient } from "@tanstack/react-query"
import { Gauge, UserPlus, Users } from "lucide-react"
import { type FormEvent, useState } from "react"

import { type PlanDetail, type PlanInvitation, PlansService } from "@/client"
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
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import useCustomToast from "@/hooks/useCustomToast"
import { fmtDate, fmtKm, TZ } from "@/lib/format"
import { AMBITIONS, DAYS } from "@/lib/plans"

/** What sharing means, said before the partner's data is used. */
const SHARING =
  "The plan is built for the weaker of you in every respect: recent training, longest run, age and weight. Easy and long runs are at the slower partner's pace; tempo and interval paces follow each one's own fitness. Each of you sees whether the other ran a session, not the runs themselves. Both of you read the plan, its notes and the weekly reviews, and either can ask for changes, which apply once you both accept."

/** The partner bar of a plan: invite, invitation pending, or shared. */
export function PartnerBar({
  plan,
  disabled,
}: {
  plan: PlanDetail
  disabled: boolean
}) {
  const qc = useQueryClient()
  const { showErrorToast, showSuccessToast } = useCustomToast()
  const [inviting, setInviting] = useState(false)
  const [ending, setEnding] = useState(false)
  const [email, setEmail] = useState("")
  const [busy, setBusy] = useState(false)
  const partner = plan.partner
  const owner = plan.role === "owner"
  const refresh = () => qc.invalidateQueries({ queryKey: ["plans"] })

  const invite = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    try {
      await PlansService.invitePartner({
        path: { id: plan.id },
        query: { tz: TZ },
        body: { email: email.trim() },
      })
      showSuccessToast("Invitation sent: it shows on their Plan page")
      setInviting(false)
      setEmail("")
      await refresh()
    } catch (err) {
      showErrorToast((err as Error).message || "Could not send the invitation")
    } finally {
      setBusy(false)
    }
  }
  const end = async () => {
    setBusy(true)
    try {
      await PlansService.removePartner({ path: { id: plan.id } })
      setEnding(false)
      await refresh()
    } catch (err) {
      showErrorToast((err as Error).message || "Could not change the plan")
    } finally {
      setBusy(false)
    }
  }

  const endLabel = !owner
    ? "Leave the shared plan"
    : partner?.status === "invited"
      ? "Cancel the invitation"
      : `Stop sharing with ${partner?.name}`

  return (
    <div
      className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-muted/50 px-3 py-2 text-sm"
      data-testid="plan-partner"
    >
      <span className="flex min-w-0 items-center gap-2">
        <Users className="size-4 shrink-0 text-muted-foreground" />
        {!partner ? (
          <span className="text-muted-foreground">
            Training with someone? Share this plan with a running partner.
          </span>
        ) : partner.status === "invited" ? (
          <span>
            Invitation sent to <strong>{partner.name}</strong>: waiting for them
            to accept.
          </span>
        ) : (
          <span>
            Shared with <strong>{partner.name}</strong>
            {partner.role === "owner" ? " (their plan)" : ""} ·{" "}
            {partner.done_sessions} / {partner.planned_sessions} sessions done
          </span>
        )}
      </span>
      {!partner && owner ? (
        <Button
          size="sm"
          variant="outline"
          disabled={disabled}
          onClick={() => setInviting(true)}
        >
          <UserPlus className="size-4" /> Invite a partner
        </Button>
      ) : partner ? (
        <Button size="sm" variant="ghost" onClick={() => setEnding(true)}>
          {owner
            ? partner.status === "invited"
              ? "Cancel"
              : "Stop sharing"
            : "Leave"}
        </Button>
      ) : null}
      {plan.pace_factor && partner && (
        <p className="flex w-full items-start gap-1.5 text-xs text-muted-foreground">
          <Gauge className="mt-px size-3.5 shrink-0" />
          <span>
            Tempo and interval paces are set for your fitness (
            {Math.round(Math.abs(1 - plan.pace_factor) * 100)}%{" "}
            {plan.pace_factor < 1 ? "faster" : "slower"} than {partner.name}
            's); easy and long runs are at the shared pace.
          </span>
        </p>
      )}

      <Dialog open={inviting} onOpenChange={setInviting}>
        <DialogContent className="sm:max-w-md">
          <form onSubmit={invite} className="flex flex-col gap-4">
            <DialogHeader>
              <DialogTitle>Invite a running partner</DialogTitle>
              <DialogDescription>
                They need an account on this server. Once they accept, the rest
                of the plan is rebuilt for both of you.
              </DialogDescription>
            </DialogHeader>
            <p className="text-xs text-muted-foreground">{SHARING}</p>
            <div className="grid gap-1.5">
              <Label htmlFor="partner-email">Their email</Label>
              <Input
                id="partner-email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setInviting(false)}
              >
                Cancel
              </Button>
              <LoadingButton type="submit" loading={busy}>
                Send invitation
              </LoadingButton>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={ending} onOpenChange={setEnding}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{endLabel}?</DialogTitle>
            <DialogDescription>
              {owner
                ? "The calendar stays as it is: rebuild it if you want it built for you alone."
                : "The plan stays with its owner. Create your own plan from the Plan page."}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEnding(false)}>
              Cancel
            </Button>
            <LoadingButton loading={busy} onClick={() => void end()}>
              {endLabel}
            </LoadingButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

/** Invitations to share another athlete's plan, with what accepting means. */
export function Invitations({
  invitations,
  busy,
  onAccept,
}: {
  invitations: PlanInvitation[]
  busy: boolean
  onAccept: (planId: string) => void
}) {
  const qc = useQueryClient()
  const { showErrorToast } = useCustomToast()
  const decline = async (planId: string) => {
    try {
      await PlansService.removePartner({ path: { id: planId } })
    } catch (err) {
      showErrorToast((err as Error).message)
    }
    await qc.invalidateQueries({ queryKey: ["plans"] })
  }
  return (
    <div className="flex flex-col gap-3">
      {invitations.map((inv) => (
        <Card
          key={inv.plan_id}
          className="border-primary/60"
          data-testid="plan-invitation"
        >
          <CardContent className="flex flex-col gap-3">
            <div className="flex items-start gap-3">
              <Users className="mt-0.5 size-5 shrink-0 text-primary" />
              <div className="flex flex-col gap-1">
                <p className="font-semibold">
                  {inv.owner_name} invited you to train together
                </p>
                <p className="text-sm text-muted-foreground">
                  {inv.race_name} · {fmtKm(inv.race_distance_m, 1)} km ·{" "}
                  {fmtDate(inv.race_date)} ·{" "}
                  {inv.run_days.map((d) => DAYS[d].short).join(", ")} ·{" "}
                  {AMBITIONS.find((a) => a.value === inv.ambition)?.label}
                </p>
              </div>
            </div>
            <p className="text-xs text-muted-foreground">
              {SHARING} Accepting uses your runs, records, weight, height and
              age to build the plan and sends a summary of them to the AI
              service. Your own active plan is archived.
            </p>
            <div className="flex flex-wrap gap-2">
              <LoadingButton
                loading={busy}
                onClick={() => onAccept(inv.plan_id)}
              >
                Accept and rebuild the plan
              </LoadingButton>
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => void decline(inv.plan_id)}
              >
                Decline
              </Button>
            </div>
          </CardContent>
        </Card>
      ))}
    </div>
  )
}
