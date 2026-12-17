"""Agentic loop of the AI coach (Claude Messages API, streaming, client tools).

One call to :func:`run_turn` handles one athlete message: it streams Claude's
answer, runs the data tools Claude asks for (tenant-scoped, read-only), loops
until Claude stops calling tools, and persists the turn.

Design notes
* The history sent to the API is append-only: system prompt and tools never
  change, per-turn facts live in the user turn, and assistant content blocks
  (thinking signatures included) are stored and replayed verbatim. That keeps
  the prompt cache warm and Claude's earlier reasoning valid; the
  ``drop_block`` binding guards older threads after a prompt upgrade.
* Refusals are retried server-side on a fallback model (``fallbacks``). If the
  whole chain refuses, or anything fails, the turn is kept for display but
  excluded from the model's context.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from typing import Any

import anthropic
from sqlmodel import Session, col, func, select

from app.coach.prompt import SYSTEM_PROMPT
from app.coach.tools import TOOLS_BY_NAME, ToolContext, run_tool, tool_definitions
from app.core.config import settings
from app.models import Activity, CoachMessage, CoachThread, get_datetime_utc
from app.services.scope import TenantScope

logger = logging.getLogger(__name__)

BETAS = ["server-side-fallback-2026-07-01", "thinking-binding-controls-2026-08-01"]
MAX_TOOL_ROUNDS = 8
MAX_JSON_RETRIES = 2
DEFAULT_TITLE = "New conversation"
REFUSAL_TEXT = (
    "I can't help with that request. Try rephrasing it, or ask me about your"
    " training, races or recovery."
)
TRUNCATED_NOTE = "\n\n*(The answer was cut short: ask me to continue.)*"

# Content-block fields the API accepts back; anything else the SDK adds to the
# parsed response (e.g. helper fields) is dropped before storage/replay.
_ECHO_FIELDS = {
    "text": {"type", "text", "citations"},
    "thinking": {"type", "thinking", "signature"},
    "redacted_thinking": {"type", "data"},
    "tool_use": {"type", "id", "name", "input"},
}
# Before the last fallback boundary only these may be echoed (fallback rules).
_KEEP_BEFORE_FALLBACK = {"text", "fallback"}


@dataclass
class CoachEvent:
    event: str  # start | status | tool | delta | done | error
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Usage:
    input: int = 0
    output: int = 0
    cache_read: int = 0

    def add(self, usage: Any) -> None:
        if usage is None:
            return
        self.input += (getattr(usage, "input_tokens", 0) or 0) + (
            getattr(usage, "cache_creation_input_tokens", 0) or 0
        )
        self.output += getattr(usage, "output_tokens", 0) or 0
        self.cache_read += getattr(usage, "cache_read_input_tokens", 0) or 0


def create_client() -> anthropic.Anthropic:
    return anthropic.Anthropic(
        api_key=settings.ANTHROPIC_API_KEY, max_retries=2, timeout=300.0
    )


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------


def _block_param(block: Any) -> dict[str, Any]:
    data: dict[str, Any] = block.to_dict(mode="json", exclude_none=True)
    keep = _ECHO_FIELDS.get(data.get("type", ""))
    return {k: v for k, v in data.items() if k in keep} if keep else data


def echo_content(blocks: list[Any]) -> list[dict[str, Any]]:
    """Assistant content as it must be sent back on the next request.

    After a mid-output fallback, thinking / tool-use blocks produced before
    the last ``fallback`` block belong to the declined attempt and are
    omitted; the boundary block itself is kept in place.
    """
    params = [_block_param(b) for b in blocks]
    last_fb = max(
        (i for i, b in enumerate(params) if b.get("type") == "fallback"), default=-1
    )
    return [
        b
        for i, b in enumerate(params)
        if i >= last_fb or b.get("type") in _KEEP_BEFORE_FALLBACK
    ]


def load_history(session: Session, thread_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.exec(
        select(CoachMessage)
        .where(
            CoachMessage.thread_id == thread_id,
            col(CoachMessage.api_content).is_not(None),
        )
        .order_by(col(CoachMessage.seq))
    ).all()
    return [{"role": m.role, "content": m.api_content} for m in rows]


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


# ---------------------------------------------------------------------------
# The turn
# ---------------------------------------------------------------------------


def _friendly_error(exc: Exception) -> str:
    if isinstance(exc, anthropic.RateLimitError):
        return "The coach is busy right now. Please try again in a minute."
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "The coach is not configured correctly (API key rejected)."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Could not reach the coach service. Check the connection and retry."
    if isinstance(exc, anthropic.APIStatusError):
        return f"The coach service returned an error ({exc.status_code}). Please retry."
    return "Something went wrong while the coach was answering. Please retry."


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
        user_content = [
            {
                "type": "text",
                "text": context_block(datetime.now(tz), tz_name, focus, tz),
            },
            {"type": "text", "text": user_text},
        ]
        seq += 1
        user_row = CoachMessage(
            thread_id=thread_id,
            tenant_id=scope.tenant_id,
            user_id=scope.user_id,
            seq=seq,
            role="user",
            visible=True,
            text=user_text,
            api_content=user_content,
        )
        session.add(user_row)
        session.add(thread)
        session.commit()

        messages = [*history, {"role": "user", "content": user_content}]
        pending: list[CoachMessage] = []
        texts: list[str] = []
        tools_used: list[str] = []
        usage = _Usage()
        status = "ok"
        model_used: str | None = None
        error: str | None = None
        ctx = ToolContext(session=session, scope=scope, tz=tz)

        try:
            rounds = 0
            json_retries = 0
            while True:
                final_round = rounds >= MAX_TOOL_ROUNDS
                params: dict[str, Any] = {
                    "model": settings.COACH_MODEL,
                    "max_tokens": settings.COACH_MAX_TOKENS,
                    "system": [
                        {
                            "type": "text",
                            "text": SYSTEM_PROMPT,
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                    "tools": tool_definitions(),
                    "messages": messages,
                    "thinking": {
                        "type": "adaptive",
                        "block_binding": {"prefix_mismatch_behavior": "drop_block"},
                    },
                    "output_config": {"effort": settings.COACH_EFFORT},
                    "cache_control": {"type": "ephemeral"},
                    "metadata": {"user_id": str(scope.user_id)},
                    "betas": BETAS,
                    "fallbacks": "default",
                }
                if final_round:
                    params["tool_choice"] = {"type": "none"}

                round_text_started = False
                try:
                    with client.beta.messages.stream(**params) as stream:
                        for ev in stream:
                            if ev.type == "content_block_start":
                                kind = ev.content_block.type
                                if kind == "tool_use":
                                    tool = TOOLS_BY_NAME.get(ev.content_block.name)
                                    yield CoachEvent(
                                        "tool",
                                        {
                                            "name": ev.content_block.name,
                                            "label": tool.label if tool else "Working",
                                            "state": "running",
                                        },
                                    )
                                elif kind in ("thinking", "redacted_thinking"):
                                    yield CoachEvent("status", {"state": "thinking"})
                                elif kind == "text" and (texts or round_text_started):
                                    # Separate text blocks that follow each other
                                    yield CoachEvent("delta", {"text": "\n\n"})
                                    texts.append("\n\n")
                            elif ev.type == "text":
                                round_text_started = True
                                texts.append(ev.text)
                                yield CoachEvent("delta", {"text": ev.text})
                        message = stream.get_final_message()
                except ValueError:
                    # Tool-input JSON the SDK could not parse at all: there is
                    # no tool_use id to answer, so re-issue the round (bounded).
                    json_retries += 1
                    if json_retries > MAX_JSON_RETRIES:
                        raise
                    continue
                json_retries = 0
                usage.add(message.usage)
                model_used = getattr(message, "model", None) or settings.COACH_MODEL

                if message.stop_reason == "refusal":
                    status = "refused"
                    break

                content = echo_content(list(message.content))
                tool_uses = [b for b in content if b.get("type") == "tool_use"]
                truncated = message.stop_reason in (
                    "max_tokens",
                    "model_context_window_exceeded",
                )
                if truncated and tool_uses:
                    # A cut-off tool input parses as a partial object: never run it.
                    content = [b for b in content if b.get("type") != "tool_use"]
                    tool_uses = []
                messages.append({"role": "assistant", "content": content})
                seq += 1
                pending.append(
                    CoachMessage(
                        thread_id=thread_id,
                        tenant_id=scope.tenant_id,
                        user_id=scope.user_id,
                        seq=seq,
                        role="assistant",
                        api_content=content,
                        model=model_used,
                    )
                )
                if truncated:
                    status = "truncated"
                    break
                if message.stop_reason == "pause_turn":
                    rounds += 1
                    continue
                if not tool_uses:
                    break

                results: list[dict[str, Any]] = []
                for block in tool_uses:
                    output, is_error = run_tool(ctx, block["name"], block.get("input"))
                    if not is_error and block["name"] not in tools_used:
                        tools_used.append(block["name"])
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block["id"],
                            "content": output,
                            **({"is_error": True} if is_error else {}),
                        }
                    )
                    tool = TOOLS_BY_NAME.get(block["name"])
                    yield CoachEvent(
                        "tool",
                        {
                            "name": block["name"],
                            "label": tool.label if tool else "Working",
                            "state": "error" if is_error else "done",
                        },
                    )
                messages.append({"role": "user", "content": results})
                seq += 1
                pending.append(
                    CoachMessage(
                        thread_id=thread_id,
                        tenant_id=scope.tenant_id,
                        user_id=scope.user_id,
                        seq=seq,
                        role="user",
                        api_content=results,
                    )
                )
                rounds += 1
        except Exception as exc:  # report every failure to the client
            logger.exception("Coach turn failed")
            status = "error"
            error = _friendly_error(exc)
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
                        "cache_read_tokens": usage.cache_read,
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
    usage: _Usage,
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
    thread.cache_read_tokens += usage.cache_read
    thread.updated_at = get_datetime_utc()
    thread.busy_since = None
    session.add(thread)
    session.commit()
    session.refresh(final)
    return final
