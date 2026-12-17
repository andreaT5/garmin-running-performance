/**
 * Streaming client for the AI coach (`POST /coach/threads/{id}/messages`).
 *
 * The endpoint answers with Server-Sent Events; `EventSource` cannot POST or
 * send an Authorization header, so the stream is read with `fetch`.
 */
import { TZ } from "@/lib/format"

export type ToolState = "running" | "done" | "error"

export interface CoachToolEvent {
  name: string
  label: string
  state: ToolState
}

export interface CoachDone {
  message_id: string
  status: "ok" | "truncated"
  text: string
  tools_used: string[]
  model: string | null
  usage: {
    input_tokens: number
    output_tokens: number
    cache_read_tokens: number
  }
}

export interface CoachHandlers {
  onStart?: (data: { thread_id: string; title: string }) => void
  onThinking?: () => void
  onTool?: (tool: CoachToolEvent) => void
  onDelta?: (text: string) => void
  onDone?: (data: CoachDone) => void
  onError?: (data: { text: string; status: string }) => void
}

/** Labels of the coach's data tools (mirrors the backend registry). */
export const TOOL_LABELS: Record<string, string> = {
  get_athlete_snapshot: "Current fitness",
  list_activities: "Your runs",
  get_activity_details: "Run analysis",
  get_training_trends: "Training trends",
  get_fitness_history: "Fitness & fatigue",
  get_records_and_predictions: "Records & predictions",
  get_goals: "Goals",
}

export class CoachRequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message)
  }
}

function dispatch(raw: string, h: CoachHandlers) {
  let event = "message"
  const data: string[] = []
  for (const line of raw.split(/\r?\n/)) {
    if (line.startsWith("event:")) event = line.slice(6).trim()
    else if (line.startsWith("data:"))
      data.push(line.slice(5).replace(/^ /, ""))
  }
  if (!data.length) return // comments / keep-alives
  const payload = JSON.parse(data.join("\n"))
  switch (event) {
    case "start":
      h.onStart?.(payload)
      break
    case "status":
      if (payload.state === "thinking") h.onThinking?.()
      break
    case "tool":
      h.onTool?.(payload)
      break
    case "delta":
      h.onDelta?.(payload.text)
      break
    case "done":
      h.onDone?.(payload)
      break
    case "error":
      h.onError?.(payload)
      break
  }
}

export async function streamCoachReply(
  threadId: string,
  content: string,
  handlers: CoachHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const base = import.meta.env.VITE_API_URL ?? ""
  const res = await fetch(
    `${base}/api/v1/coach/threads/${threadId}/messages?tz=${encodeURIComponent(TZ)}`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        Authorization: `Bearer ${localStorage.getItem("access_token") ?? ""}`,
      },
      body: JSON.stringify({ content }),
      signal,
    },
  )
  if (!res.ok || !res.body) {
    let detail = `The coach could not answer (HTTP ${res.status})`
    try {
      const body = await res.json()
      if (typeof body?.detail === "string") detail = body.detail
      else if (Array.isArray(body?.detail) && body.detail[0]?.msg)
        detail = String(body.detail[0].msg)
    } catch {
      // keep the generic message
    }
    throw new CoachRequestError(detail, res.status)
  }

  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ""
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    for (
      let m = buffer.match(/\r?\n\r?\n/);
      m && m.index !== undefined;
      m = buffer.match(/\r?\n\r?\n/)
    ) {
      dispatch(buffer.slice(0, m.index), handlers)
      buffer = buffer.slice(m.index + m[0].length)
    }
  }
  if (buffer.trim()) dispatch(buffer, handlers)
}
