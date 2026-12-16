import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlmodel import col

from app.api.deps import ScopeDep, SessionDep, TimezoneDep
from app.models import (
    Goal,
    GoalCreate,
    GoalPublic,
    GoalsPublic,
    GoalUpdate,
    Message,
)
from app.services.goals import goals_with_progress

router = APIRouter(prefix="/goals", tags=["goals"])


def _get_goal(session: SessionDep, scope: ScopeDep, id: uuid.UUID) -> Goal:
    goal = scope.get(session, Goal, id)
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")
    return goal


@router.get("/", response_model=GoalsPublic)
def read_goals(session: SessionDep, scope: ScopeDep, tz: TimezoneDep) -> Any:
    """All goals with live progress, projection and status."""
    goals = session.exec(
        scope.select(Goal).order_by(
            col(Goal.is_active).desc(), col(Goal.created_at).desc()
        )
    ).all()
    data = goals_with_progress(session, goals, scope, tz)
    return GoalsPublic(data=data, count=len(data))  # type: ignore[arg-type]


@router.post("/", response_model=GoalPublic)
def create_goal(
    session: SessionDep, scope: ScopeDep, tz: TimezoneDep, goal_in: GoalCreate
) -> Any:
    goal = Goal.model_validate(
        goal_in, update={"tenant_id": scope.tenant_id, "user_id": scope.user_id}
    )
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goals_with_progress(session, [goal], scope, tz)[0]


@router.patch("/{id}", response_model=GoalPublic)
def update_goal(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    id: uuid.UUID,
    goal_in: GoalUpdate,
) -> Any:
    goal = _get_goal(session, scope, id)
    goal.sqlmodel_update(goal_in.model_dump(exclude_unset=True))
    if goal.start_date and goal.end_date and goal.end_date < goal.start_date:
        raise HTTPException(status_code=422, detail="end_date must be after start_date")
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goals_with_progress(session, [goal], scope, tz)[0]


@router.delete("/{id}")
def delete_goal(session: SessionDep, scope: ScopeDep, id: uuid.UUID) -> Message:
    goal = _get_goal(session, scope, id)
    session.delete(goal)
    session.commit()
    return Message(message="Goal deleted successfully")
