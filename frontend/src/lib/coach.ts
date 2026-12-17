/**
 * Streaming client for the AI coach (`POST /coach/threads/{id}/messages`).
 */
import { ApiStreamError, postEventStream } from "@/lib/sse"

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
    cached_tokens: number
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
  get_training_plan: "Training plan",
}

export { ApiStreamError as CoachRequestError }

export function streamCoachReply(
  threadId: string,
  content: string,
  h: CoachHandlers,
  signal?: AbortSignal,
): Promise<void> {
  return postEventStream(
    `/coach/threads/${threadId}/messages`,
    { content },
    (event, payload) => {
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
    },
    { signal, fallback: "The coach could not answer" },
  )
}
