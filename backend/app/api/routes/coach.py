import uuid
from collections.abc import Iterator
from datetime import timedelta
from functools import lru_cache
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlmodel import Session, col, func, select

from app.ai.client import create_client, provider_name
from app.api.deps import ScopeDep, SessionDep, TimezoneDep
from app.coach import engine as coach
from app.core.config import settings
from app.core.db import engine as db_engine
from app.models import (
    Activity,
    CoachMessage,
    CoachMessageIn,
    CoachMessagePublic,
    CoachMessageStatus,
    CoachStatus,
    CoachThread,
    CoachThreadCreate,
    CoachThreadDetail,
    CoachThreadPublic,
    CoachThreadsPublic,
    Message,
    get_datetime_utc,
)
from app.services.scope import TenantScope

router = APIRouter(prefix="/coach", tags=["coach"])

MAX_USER_MESSAGES_PER_THREAD = 60
BUSY_TIMEOUT = timedelta(minutes=10)


@lru_cache(maxsize=1)
def _shared_client() -> Any:
    return create_client()


def get_ai_client() -> Any:
    """The OpenAI-compatible client of the configured provider (tests override it).

    ``None`` when AI is off, so routes can answer 503 instead of failing here.
    """
    return _shared_client() if settings.ai_enabled else None


def require_ai() -> None:
    if not settings.ai_enabled:
        raise HTTPException(
            status_code=503,
            detail="AI features are not enabled on this server (no AI_API_KEY)",
        )


def _get_thread(session: Session, scope: TenantScope, id: uuid.UUID) -> CoachThread:
    thread = scope.get(session, CoachThread, id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return thread


@router.get("/status", response_model=CoachStatus)
def read_status(session: SessionDep, scope: ScopeDep) -> Any:
    """Whether the coach is available, and the athlete's usage of the daily quota."""
    return CoachStatus(
        enabled=settings.ai_enabled,
        provider=provider_name() if settings.ai_enabled else None,
        model=settings.AI_MODEL if settings.ai_enabled else None,
        daily_limit=settings.COACH_DAILY_MESSAGES,
        used_today=coach.messages_today(session, scope.user_id),
    )


@router.get("/threads", response_model=CoachThreadsPublic)
def read_threads(
    session: SessionDep,
    scope: ScopeDep,
    activity_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Any:
    """Conversations, most recent first (optionally the debriefs of one run)."""
    stmt = scope.select(CoachThread)
    if activity_id is not None:
        stmt = stmt.where(CoachThread.activity_id == activity_id)
    threads = session.exec(
        stmt.order_by(col(CoachThread.updated_at).desc()).limit(limit)
    ).all()
    return CoachThreadsPublic(
        data=[CoachThreadPublic.model_validate(t) for t in threads], count=len(threads)
    )


@router.post("/threads", response_model=CoachThreadPublic)
def create_thread(
    session: SessionDep, scope: ScopeDep, thread_in: CoachThreadCreate
) -> Any:
    """Start a conversation; with `activity_id` it is a debrief of that run."""
    require_ai()
    title = thread_in.title or coach.DEFAULT_TITLE
    if thread_in.activity_id is not None:
        activity = scope.get(session, Activity, thread_in.activity_id)
        if activity is None:
            raise HTTPException(status_code=404, detail="Activity not found")
        title = thread_in.title or f"Debrief · {activity.name}"[:200]
    thread = CoachThread(
        tenant_id=scope.tenant_id,
        user_id=scope.user_id,
        activity_id=thread_in.activity_id,
        title=title,
    )
    session.add(thread)
    session.commit()
    session.refresh(thread)
    return thread


@router.get("/threads/{id}", response_model=CoachThreadDetail)
def read_thread(session: SessionDep, scope: ScopeDep, id: uuid.UUID) -> Any:
    """A conversation with its visible messages."""
    thread = _get_thread(session, scope, id)
    rows = session.exec(
        select(CoachMessage)
        .where(CoachMessage.thread_id == thread.id, col(CoachMessage.visible))
        .order_by(col(CoachMessage.seq))
    ).all()
    return CoachThreadDetail(
        **CoachThreadPublic.model_validate(thread).model_dump(),
        messages=[
            CoachMessagePublic(
                id=m.id,
                role=m.role,
                text=m.text or "",
                status=cast(CoachMessageStatus, m.status),
                tools_used=m.tools_used or [],
                model=m.model,
                created_at=m.created_at,
            )
            for m in rows
        ],
    )


@router.delete("/threads/{id}")
def delete_thread(session: SessionDep, scope: ScopeDep, id: uuid.UUID) -> Message:
    thread = _get_thread(session, scope, id)
    session.delete(thread)
    session.commit()
    return Message(message="Conversation deleted")


def reserve_turn(
    session: SessionDep,
    scope: ScopeDep,
    id: uuid.UUID,
    # Declared here so an invalid body is a 422 *before* the thread is locked.
    message_in: CoachMessageIn,  # noqa: ARG001
) -> CoachThread:
    """Validate and lock the thread before the stream opens (errors stay HTTP)."""
    require_ai()
    if coach.messages_today(session, scope.user_id) >= settings.COACH_DAILY_MESSAGES:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Daily coach limit reached ({settings.COACH_DAILY_MESSAGES} messages"
                " per 24 h). Try again later."
            ),
        )
    thread = session.exec(
        scope.select(CoachThread).where(CoachThread.id == id).with_for_update()
    ).first()
    if thread is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    now = get_datetime_utc()
    if thread.busy_since and now - thread.busy_since < BUSY_TIMEOUT:
        raise HTTPException(
            status_code=409, detail="The coach is still answering in this conversation"
        )
    user_messages = session.exec(
        select(func.count())
        .select_from(CoachMessage)
        .where(
            CoachMessage.thread_id == thread.id,
            CoachMessage.role == "user",
            col(CoachMessage.visible),
        )
    ).one()
    if user_messages >= MAX_USER_MESSAGES_PER_THREAD:
        raise HTTPException(
            status_code=409,
            detail="This conversation is full: start a new one to keep going",
        )
    thread.busy_since = now
    session.add(thread)
    session.commit()
    session.refresh(thread)
    return thread


def _release(thread_id: uuid.UUID) -> None:
    with Session(db_engine) as session:
        thread = session.get(CoachThread, thread_id)
        if thread is not None and thread.busy_since is not None:
            thread.busy_since = None
            session.add(thread)
            session.commit()


@router.post("/threads/{id}/messages", response_class=EventSourceResponse)
def post_message(
    thread: Annotated[CoachThread, Depends(reserve_turn)],
    message_in: CoachMessageIn,
    scope: ScopeDep,
    tz: TimezoneDep,
    client: Annotated[Any, Depends(get_ai_client)],
) -> Iterator[ServerSentEvent]:
    """Send a message and stream the coach's answer as Server-Sent Events.

    Events: `start`, `status` (thinking), `tool` (a data lookup running /
    done), `delta` (answer text), then `done` (final message, token usage)
    or `error`.
    """
    thread_id = thread.id
    try:
        for ev in coach.run_turn(
            client=client,
            session_factory=lambda: Session(db_engine),
            scope=scope,
            thread_id=thread_id,
            user_text=message_in.content.strip(),
            tz=tz,
            tz_name=str(getattr(tz, "key", tz)),
        ):
            yield ServerSentEvent(data=ev.data, event=ev.event)
    finally:
        _release(thread_id)
