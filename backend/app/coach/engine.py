"""Agentic loop of the AI coach (OpenAI-compatible Chat Completions, streaming).

One call to :func:`run_turn` handles one athlete message: it streams the
model's answer, runs the data tools the model asks for (tenant-scoped,
read-only), loops until the model stops calling tools, and persists the turn.

Design notes
* The history is append-only: the system prompt and tools never change,
  per-turn facts (today's date, the run being debriefed) live in the user
  message, and assistant/tool messages are stored and replayed as sent. That
  keeps the provider's prefix cache warm.
* Tool arguments are validated before a tool runs; malformed or truncated
  calls are answered with an error (or not run at all) instead of guessing.
* A failed, refused or interrupted turn is kept for display but excluded from
  the model's context.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from typing import Any

from sqlmodel import Session, col, func, select

from app.ai.client import STREAM_USAGE, Usage, friendly_error, stream_chat
from app.coach.prompt import SYSTEM_PROMPT
from app.coach.tools import TOOLS_BY_NAME, ToolContext, run_tool, tool_definitions
from app.core.config import settings
from app.models import Activity, CoachMessage, CoachThread, get_datetime_utc
from app.services.scope import TenantScope

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 8
DEFAULT_TITLE = "New conversation"
REFUSAL_TEXT = (
    "I can't help with that request. Try rephrasing it, or ask me about your"
    " training, races or recovery."
)
TRUNCATED_NOTE = "\n\n*(The answer was cut short: ask me to continue.)*"


@dataclass
class CoachEvent:
    event: str  # start | status | tool | delta | done | error
    data: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------


def load_history(session: Session, thread_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.exec(
        select(CoachMessage)
        .where(
            CoachMessage.thread_id == thread_id,
            col(CoachMessage.api_content).is_not(None),
        )
        .order_by(col(CoachMessage.seq))
    ).all()
    return [message for m in rows for message in (m.api_content or [])]


def context_block(
    now: datetime, tz_name: str, focus: Activity | None, tz: tzinfo
) -> str:
    lines = [f"Today: {now:%A %d %B %Y, %H:%M} ({tz_name})."]
    if focus is not None:
        lines.append(
            "Focus run for this conversation (debrief it): "
            f'id={focus.id}, "{focus.name}", '
            f"{focus.start_time.astimezone(tz):%Y-%m-%d %H:%M}, "
            f"{(focus.distance_m or 0) / 1000:.2f} km."
        )
    return "<context>\n" + "\n".join(lines) + "\n</context>"


def messages_today(session: Session, user_id: uuid.UUID) -> int:
    """Athlete messages in the last 24 h (the per-user cost guard)."""
    return session.exec(
        select(func.count())
        .select_from(CoachMessage)
        .where(
            CoachMessage.user_id == user_id,
            CoachMessage.role == "user",
            col(CoachMessage.visible),
            CoachMessage.created_at >= get_datetime_utc() - timedelta(hours=24),
        )
    ).one()


def thread_title(text: str) -> str:
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    if not first:
        return DEFAULT_TITLE
    return first if len(first) <= 80 else first[:77].rstrip() + "..."


def _tool_event(name: str, state: str) -> CoachEvent:
    tool = TOOLS_BY_NAME.get(name)
    return CoachEvent(
        "tool",
        {"name": name, "label": tool.label if tool else "Working", "state": state},
    )


def _run_call(ctx: ToolContext, call: dict[str, str]) -> tuple[str, bool]:
    try:
        args = json.loads(call["arguments"] or "{}")
    except json.JSONDecodeError:
        return (
            "Error: the arguments were not valid JSON; call the tool again with a"
            " JSON object matching its schema.",
            True,
        )
    output, is_error = run_tool(ctx, call["name"], args)
    return (f"Error: {output}" if is_error else output), is_error


# ---------------------------------------------------------------------------
# The turn
# ---------------------------------------------------------------------------


def run_turn(
    *,
    client: Any,
    session_factory: Callable[[], Session],
    scope: TenantScope,
    thread_id: uuid.UUID,
    user_text: str,
    tz: tzinfo,
    tz_name: str,
) -> Iterator[CoachEvent]:
    """Stream one coach turn as :class:`CoachEvent` items (see module doc)."""
    with session_factory() as session:
        thread = session.get(CoachThread, thread_id)
        assert thread is not None
        if thread.title == DEFAULT_TITLE:
            thread.title = thread_title(user_text)
        # Announce before writing anything: a client that disconnects here
        # leaves no trace in the thread.
        yield CoachEvent("start", {"thread_id": str(thread_id), "title": thread.title})
        history = load_history(session, thread_id)
        seq = (
            session.exec(
                select(func.max(CoachMessage.seq)).where(
                    CoachMessage.thread_id == thread_id
                )
            ).one()
            or 0
        )
        focus = (
            scope.get(session, Activity, thread.activity_id)
            if thread.activity_id and not history
            else None
        )
        user_message = {
            "role": "user",
            "content": context_block(datetime.now(tz), tz_name, focus, tz)
            + "\n\n"
            + user_text,
        }
        seq += 1
        user_row = CoachMessage(
            thread_id=thread_id,
            tenant_id=scope.tenant_id,
            user_id=scope.user_id,
            seq=seq,
            role="user",
            visible=True,
            text=user_text,
            api_content=[user_message],
        )
        session.add(user_row)
        session.add(thread)
        session.commit()

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *history,
            user_message,
        ]
        pending: list[CoachMessage] = []
        texts: list[str] = []
        tools_used: list[str] = []
        usage = Usage()
        status = "ok"
        model_used: str | None = None
        error: str | None = None
        ctx = ToolContext(session=session, scope=scope, tz=tz)

        def add_pending(role: str, api_content: list[dict[str, Any]]) -> None:
            nonlocal seq
            seq += 1
            pending.append(
                CoachMessage(
                    thread_id=thread_id,
                    tenant_id=scope.tenant_id,
                    user_id=scope.user_id,
                    seq=seq,
                    role=role,
                    api_content=api_content,
                    model=model_used,
                )
            )

        try:
            rounds = 0
            while True:
                params: dict[str, Any] = {
                    "model": settings.AI_MODEL,
                    "messages": messages,
                    "max_tokens": settings.AI_CHAT_MAX_TOKENS,
                    "temperature": 0.4,
                    "tools": tool_definitions(),
                    # Last round: answer with what has been gathered so far
                    "tool_choice": "none" if rounds >= MAX_TOOL_ROUNDS else "auto",
                }
                round_text: list[str] = []
                result = None
                for ev in stream_chat(client, params, features=[STREAM_USAGE]):
                    if ev.kind == "thinking":
                        yield CoachEvent("status", {"state": "thinking"})
                    elif ev.kind == "text":
                        if not round_text and texts:
                            # Keep answers from successive rounds apart
                            texts.append("\n\n")
                            yield CoachEvent("delta", {"text": "\n\n"})
                        round_text.append(ev.text)
                        texts.append(ev.text)
                        yield CoachEvent("delta", {"text": ev.text})
                    elif ev.kind == "tool":
                        yield _tool_event(ev.text, "running")
                    else:
                        result = ev.completion
                assert result is not None
                usage.input += result.usage.input
                usage.output += result.usage.output
                usage.cached += result.usage.cached
                model_used = result.model or settings.AI_MODEL

                if result.refused:
                    status = "refused"
                    break
                calls = [] if result.truncated else result.tool_calls
                for call in calls:
                    call["id"] = call["id"] or f"call{uuid.uuid4().hex[:9]}"
                text = "".join(round_text)
                assistant: dict[str, Any] = {"role": "assistant"}
                if calls:
                    # Some providers refuse text and tool calls in one message
                    assistant["content"] = None
                    assistant["tool_calls"] = [
                        {
                            "id": c["id"],
                            "type": "function",
                            "function": {
                                "name": c["name"],
                                "arguments": c["arguments"] or "{}",
                            },
                        }
                        for c in calls
                    ]
                else:
                    assistant["content"] = text or "(No answer.)"
                messages.append(assistant)
                add_pending("assistant", [assistant])
                if result.truncated:
                    status = "truncated"
                    break
                if not calls:
                    break

                results: list[dict[str, Any]] = []
                for call in calls:
                    output, is_error = _run_call(ctx, call)
                    if not is_error and call["name"] not in tools_used:
                        tools_used.append(call["name"])
                    results.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "name": call["name"],
                            "content": output,
                        }
                    )
                    yield _tool_event(call["name"], "error" if is_error else "done")
                messages.extend(results)
                add_pending("tool", results)
                rounds += 1
        except Exception as exc:  # report every failure to the client
            logger.exception("Coach turn failed")
            status = "error"
            error = friendly_error(exc)
        except GeneratorExit:
            # Client went away mid-stream: keep the question, drop the turn.
            status = "error"
            error = "The answer was interrupted."
            _finish(
                session, thread, user_row, [], error, status, [], usage, model_used, seq
            )
            raise

        text = "".join(texts).strip()
        if status == "refused":
            text = REFUSAL_TEXT
        elif status == "error":
            text = error or "Something went wrong."
        elif status == "truncated":
            text = text + TRUNCATED_NOTE
        elif not text:
            text = "(No answer.)"
        final = _finish(
            session,
            thread,
            user_row,
            pending,
            text,
            status,
            tools_used,
            usage,
            model_used,
            seq,
        )
        if status in ("ok", "truncated"):
            yield CoachEvent(
                "done",
                {
                    "message_id": str(final.id),
                    "status": status,
                    "text": text,
                    "tools_used": tools_used,
                    "model": model_used,
                    "usage": {
                        "input_tokens": usage.input,
                        "output_tokens": usage.output,
                        "cached_tokens": usage.cached,
                    },
                },
            )
        else:
            yield CoachEvent(
                "error",
                {"message_id": str(final.id), "status": status, "text": text},
            )


def _finish(
    session: Session,
    thread: CoachThread,
    user_row: CoachMessage,
    pending: list[CoachMessage],
    text: str,
    status: str,
    tools_used: list[str],
    usage: Usage,
    model_used: str | None,
    seq: int,
) -> CoachMessage:
    """Persist the turn and release the thread."""
    ok = status in ("ok", "truncated")
    if ok and pending and pending[-1].role == "assistant":
        final = pending[-1]
        for row in pending:
            session.add(row)
    else:
        # Failed / refused / interrupted: the whole turn leaves the model's
        # context (history stays append-only); keep it visible for the user.
        user_row.api_content = None
        user_row.status = "error" if status != "refused" else "refused"
        session.add(user_row)
        final = CoachMessage(
            thread_id=thread.id,
            tenant_id=thread.tenant_id,
            user_id=thread.user_id,
            seq=seq + 1,
            role="assistant",
            model=model_used,
        )
        session.add(final)
    final.visible = True
    final.text = text
    final.status = status
    final.tools_used = tools_used or None
    thread.input_tokens += usage.input
    thread.output_tokens += usage.output
    thread.cache_read_tokens += usage.cached
    thread.updated_at = get_datetime_utc()
    thread.busy_since = None
    session.add(thread)
    session.commit()
    session.refresh(final)
    return final
