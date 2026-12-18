"""Shared plans: two athletes, one calendar built for the weaker of the two.

A plan's owner invites another user (who may be in another tenant); once
they accept, both see and follow the plan. Each athlete's own data is
always read with their own :class:`TenantScope`, and the other person only
sees whether a session was done, never the runs themselves.

The workouts are written for the slower partner (the "pace setter"): easy
and long runs are run together at those paces, while tempo and interval
paces are scaled for the other partner by the ratio of the two predicted
race times.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, tzinfo

from sqlmodel import Session

from app.models import (
    PlanRole,
    PlanStep,
    PlanStepBlock,
    PlanWorkout,
    TrainingPlan,
    User,
)
from app.plans.context import predicted_time
from app.services.scope import TenantScope

# Workout types whose paces follow each partner's own fitness
OWN_PACE_TYPES = ("tempo", "intervals")
PACE_FACTOR_RANGE = (0.75, 1.25)

_PACE = re.compile(
    r"(?P<a>\d{1,2}):(?P<b>[0-5]\d)"
    r"(?:(?P<sep>\s*[-–]\s*)(?P<c>\d{1,2}):(?P<d>[0-5]\d))?"
    r"(?P<unit>\s*(?:min)?\s*/\s*km)"
)


@dataclass(frozen=True)
class Member:
    user_id: uuid.UUID
    scope: TenantScope
    name: str
    role: PlanRole
    since: date | None = None  # the day the partner joined (owner: None)


def display_name(user: User | None) -> str:
    """First name, or the part of the email before the @."""
    if user is None:
        return "Your partner"
    if user.full_name and user.full_name.strip():
        return user.full_name.strip().split()[0]
    return str(user.email).split("@")[0]


def role_of(plan: TrainingPlan, user_id: uuid.UUID) -> PlanRole | None:
    if plan.user_id == user_id:
        return "owner"
    if plan.partner_user_id == user_id and plan.partner_status == "active":
        return "partner"
    return None


def is_shared(plan: TrainingPlan) -> bool:
    return plan.partner_user_id is not None and plan.partner_status == "active"


def members(session: Session, plan: TrainingPlan) -> list[Member]:
    """The owner, and the partner once they accepted."""
    owner = session.get(User, plan.user_id)
    out = [
        Member(
            user_id=plan.user_id,
            scope=TenantScope(tenant_id=plan.tenant_id, user_id=plan.user_id),
            name=display_name(owner),
            role="owner",
        )
    ]
    if is_shared(plan):
        assert plan.partner_user_id is not None
        partner = session.get(User, plan.partner_user_id)
        if partner is not None and partner.tenant_id is not None:
            out.append(
                Member(
                    user_id=partner.id,
                    scope=TenantScope(tenant_id=partner.tenant_id, user_id=partner.id),
                    name=display_name(partner),
                    role="partner",
                    since=plan.partner_since,
                )
            )
    return out


def pace_setter(
    session: Session, people: Sequence[Member], tz: tzinfo, distance_m: float
) -> Member:
    """The slower athlete (by predicted race time); the owner if unknown."""
    if len(people) == 1:
        return people[0]
    times = [predicted_time(session, m.scope, tz, distance_m) for m in people]
    if any(t is None for t in times):
        return people[0]
    return max(zip(people, times, strict=True), key=lambda mt: mt[1] or 0)[0]


def pace_factor(
    session: Session,
    pace_user_id: uuid.UUID | None,
    viewer: Member,
    people: Sequence[Member],
    tz: tzinfo,
    distance_m: float,
) -> float | None:
    """How the viewer's paces relate to those the workouts were written for.

    Below 1: the viewer is faster. None when there is nothing to scale.
    """
    if pace_user_id is None or pace_user_id == viewer.user_id:
        return None
    setter = next((m for m in people if m.user_id == pace_user_id), None)
    if setter is None:
        return None
    mine = predicted_time(session, viewer.scope, tz, distance_m)
    theirs = predicted_time(session, setter.scope, tz, distance_m)
    if not mine or not theirs:
        return None
    low, high = PACE_FACTOR_RANGE
    factor = round(min(max(mine / theirs, low), high), 3)
    return None if abs(factor - 1) < 0.01 else factor


def scale_text(text: str | None, factor: float) -> str | None:
    """Scale every "m:ss/km" (or "m:ss-m:ss/km") pace in ``text``."""
    if not text:
        return text

    def fmt(seconds: float) -> str:
        total = round(seconds)
        return f"{total // 60}:{total % 60:02d}"

    def sub(m: re.Match[str]) -> str:
        first = fmt((int(m["a"]) * 60 + int(m["b"])) * factor)
        if m["c"] is None:
            return first + m["unit"]
        second = fmt((int(m["c"]) * 60 + int(m["d"])) * factor)
        return f"{first}{m['sep']}{second}{m['unit']}"

    return _PACE.sub(sub, text)


def own_paces(w: PlanWorkout, factor: float | None) -> PlanWorkout:
    """The workout with tempo and interval paces for the viewer."""
    if not factor or w.type not in OWN_PACE_TYPES:
        return w
    return w.model_copy(
        update={
            "title": scale_text(w.title, factor) or w.title,
            "description": scale_text(w.description, factor) or "",
            "target_pace": scale_text(w.target_pace, factor),
            "steps": [
                PlanStepBlock(
                    reps=b.reps,
                    steps=[
                        PlanStep(
                            **{
                                **s.model_dump(),
                                "target_pace": scale_text(s.target_pace, factor),
                            }
                        )
                        for s in b.steps
                    ],
                )
                for b in w.steps
            ],
        }
    )
