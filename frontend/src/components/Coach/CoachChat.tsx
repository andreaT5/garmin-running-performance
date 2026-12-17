import { useQuery, useQueryClient } from "@tanstack/react-query"
import {
  AlertTriangle,
  ArrowUp,
  Check,
  Loader2,
  Search,
  Sparkles,
  Square,
} from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { type CoachMessagePublic, CoachService } from "@/client"
import { Markdown } from "@/components/Coach/Markdown"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { coachStatusQuery, coachThreadQuery } from "@/hooks/queries"
import {
  CoachRequestError,
  type CoachToolEvent,
  streamCoachReply,
  TOOL_LABELS,
} from "@/lib/coach"
import { cn } from "@/lib/utils"

interface Pending {
  /** Persisted messages shown while streaming (the rest is this turn). */
  base: number
  user: string
  text: string
  tools: CoachToolEvent[]
  thinking: boolean
  error?: string
}

export interface Suggestion {
  label: string
  prompt: string
}

export const DEFAULT_SUGGESTIONS: Suggestion[] = [
  {
    label: "How is my training going?",
    prompt:
      "How is my training going? Look at the last few weeks and tell me what is working and what to change.",
  },
  {
    label: "Plan my next week",
    prompt:
      "Plan my next 7 days of running based on my current fitness, fatigue and goals.",
  },
  {
    label: "Am I ready for a PB?",
    prompt:
      "Based on my records and current form, what race times are realistic right now, and how should I pace them?",
  },
  {
    label: "Explain my insights",
    prompt:
      "Walk me through the app's current insights about my training: which ones matter most and what should I do about them?",
  },
]

const MAX_CHARS = 4000

export function CoachChat({
  threadId,
  activityId,
  onThreadCreated,
  suggestions = DEFAULT_SUGGESTIONS,
  compact = false,
}: {
  threadId: string | null
  activityId?: string
  onThreadCreated?: (id: string) => void
  suggestions?: Suggestion[]
  compact?: boolean
}) {
  const qc = useQueryClient()
  const { data: status } = useQuery(coachStatusQuery())
  const { data: thread } = useQuery({
    ...coachThreadQuery(threadId ?? ""),
    enabled: !!threadId,
  })
  const [draft, setDraft] = useState("")
  const [pending, setPending] = useState<Pending | null>(null)
  const [requestError, setRequestError] = useState<string | null>(null)
  const abort = useRef<AbortController | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  // Thread this component just created: switching to it must not reset
  const createdHere = useRef<string | null>(null)
  const shownThread = useRef(threadId)

  useEffect(() => () => abort.current?.abort(), [])
  useEffect(() => {
    if (threadId === shownThread.current) return
    shownThread.current = threadId
    if (threadId && threadId === createdHere.current) return
    // Another conversation was opened: drop what belongs to the previous one
    abort.current?.abort()
    setPending(null)
    setDraft("")
    setRequestError(null)
  }, [threadId])
  useEffect(() => {
    if (pending || thread) bottom.current?.scrollIntoView({ block: "nearest" })
  }, [pending, thread])

  const allMessages = threadId ? (thread?.messages ?? []) : []
  // While streaming, the server may already have stored this turn's question
  const messages = pending ? allMessages.slice(0, pending.base) : allMessages
  const busy = !!pending && !pending.error
  const remaining = status
    ? Math.max(status.daily_limit - status.used_today, 0)
    : null

  const send = async (text: string) => {
    const content = text.trim()
    if (!content || busy) return
    setRequestError(null)
    setDraft("")
    setPending({
      base: allMessages.length,
      user: content,
      text: "",
      tools: [],
      thinking: true,
    })
    const controller = new AbortController()
    abort.current = controller
    let id = threadId
    try {
      if (!id) {
        const created = await CoachService.createThread({
          body: { activity_id: activityId ?? null },
        })
        id = created.data.id
        createdHere.current = id
        onThreadCreated?.(id)
      }
      await streamCoachReply(
        id,
        content,
        {
          onThinking: () => setPending((p) => p && { ...p, thinking: !p.text }),
          onTool: (tool) =>
            setPending(
              (p) =>
                p && {
                  ...p,
                  tools: upsertTool(p.tools, tool),
                },
            ),
          onDelta: (delta) =>
            setPending(
              (p) => p && { ...p, text: p.text + delta, thinking: false },
            ),
          onError: (data) => setPending((p) => p && { ...p, error: data.text }),
        },
        controller.signal,
      )
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["coach", "thread", id] }),
        qc.invalidateQueries({ queryKey: ["coach", "threads"] }),
        qc.invalidateQueries({ queryKey: ["coach", "status"] }),
      ])
      setPending(null)
    } catch (e) {
      const stopped = (e as Error)?.name === "AbortError"
      if (!stopped) {
        setDraft(content)
        setRequestError(
          e instanceof CoachRequestError
            ? e.message
            : "Could not reach the coach. Check your connection and retry.",
        )
      }
      if (id) {
        await qc.invalidateQueries({ queryKey: ["coach", "thread", id] })
        void qc.invalidateQueries({ queryKey: ["coach", "threads"] })
      }
      setPending(null)
    } finally {
      abort.current = null
    }
  }

  const empty = messages.length === 0 && !pending

  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-3"
      data-testid="coach-chat"
    >
      <div
        className={cn(
          "flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pr-1",
          compact ? "max-h-[32rem]" : "",
        )}
        aria-live="polite"
      >
        {empty && (
          <div className="flex flex-col gap-3 py-2">
            {!compact && (
              <p className="text-sm text-muted-foreground">
                Ask anything about your running. The coach reads your runs,
                trends, records and goals before answering.
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              {suggestions.map((s) => (
                <Button
                  key={s.label}
                  variant="outline"
                  size="sm"
                  className="h-auto py-1.5 whitespace-normal text-left"
                  onClick={() => void send(s.prompt)}
                >
                  <Sparkles className="size-3.5 text-primary" />
                  {s.label}
                </Button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m) => (
          <MessageBubble key={m.id} message={m} />
        ))}
        {pending && <PendingBubble pending={pending} />}
        <div ref={bottom} />
      </div>

      {requestError && (
        <p
          className="flex items-center gap-2 text-xs text-destructive"
          role="alert"
        >
          <AlertTriangle className="size-3.5" />
          {requestError}
        </p>
      )}

      <form
        className="flex flex-col gap-1.5"
        onSubmit={(e) => {
          e.preventDefault()
          void send(draft)
        }}
      >
        <div className="relative">
          <Textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value.slice(0, MAX_CHARS))}
            onKeyDown={(e) => {
              if (
                e.key === "Enter" &&
                !e.shiftKey &&
                !e.nativeEvent.isComposing
              ) {
                e.preventDefault()
                void send(draft)
              }
            }}
            placeholder={
              empty && activityId ? "Ask about this run…" : "Ask your coach…"
            }
            aria-label="Message the coach"
            className="max-h-48 min-h-12 resize-none pr-12"
            disabled={remaining === 0}
          />
          {busy ? (
            <Button
              type="button"
              size="icon"
              variant="secondary"
              className="absolute right-2 bottom-2 size-8"
              aria-label="Stop"
              onClick={() => abort.current?.abort()}
            >
              <Square className="size-3.5" />
            </Button>
          ) : (
            <Button
              type="submit"
              size="icon"
              className="absolute right-2 bottom-2 size-8"
              aria-label="Send"
              disabled={!draft.trim() || remaining === 0}
            >
              <ArrowUp className="size-4" />
            </Button>
          )}
        </div>
        <p className="text-[11px] text-muted-foreground">
          {remaining !== null && (
            <span className="tabular-nums">
              {remaining} of {status?.daily_limit} messages left today ·{" "}
            </span>
          )}
          AI can make mistakes and is not medical advice. Your training
          summaries (never GPS tracks) are sent to{" "}
          {status?.provider ?? "the AI provider"}.
        </p>
      </form>
    </div>
  )
}

function upsertTool(tools: CoachToolEvent[], tool: CoachToolEvent) {
  const i = tools.findIndex(
    (t) => t.name === tool.name && t.state === "running",
  )
  if (i < 0) return [...tools, tool]
  return tools.map((t, k) => (k === i ? tool : t))
}

function ToolChips({ tools }: { tools: CoachToolEvent[] }) {
  if (!tools.length) return null
  return (
    <ul
      className="flex flex-wrap gap-1.5"
      aria-label="Data the coach looked at"
    >
      {tools.map((t, i) => (
        <li
          key={`${t.name}-${i}`}
          className={cn(
            "flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] text-muted-foreground",
            t.state === "error" && "border-destructive/40",
          )}
        >
          {t.state === "running" ? (
            <Loader2 className="size-3 animate-spin" />
          ) : t.state === "error" ? (
            <AlertTriangle className="size-3 text-destructive" />
          ) : (
            <Check className="size-3 text-primary" />
          )}
          {t.state === "running"
            ? `${t.label}…`
            : (TOOL_LABELS[t.name] ?? t.label)}
        </li>
      ))}
    </ul>
  )
}

function UserBubble({ text }: { text: string }) {
  return (
    <div className="ml-auto max-w-[85%] rounded-2xl rounded-br-sm bg-primary/10 px-3.5 py-2 text-sm whitespace-pre-wrap">
      {text}
    </div>
  )
}

function AssistantFrame({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex gap-2.5">
      <div className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground">
        <Sparkles className="size-3.5" />
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-2">{children}</div>
    </div>
  )
}

function MessageBubble({ message }: { message: CoachMessagePublic }) {
  if (message.role === "user") return <UserBubble text={message.text} />
  const failed = message.status === "error" || message.status === "refused"
  return (
    <AssistantFrame>
      {failed ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <AlertTriangle className="size-4 text-destructive" />
          {message.text}
        </p>
      ) : (
        <>
          <ToolChips
            tools={(message.tools_used ?? []).map((name) => ({
              name,
              label: TOOL_LABELS[name] ?? name,
              state: "done" as const,
            }))}
          />
          <Markdown>{message.text}</Markdown>
        </>
      )}
    </AssistantFrame>
  )
}

function PendingBubble({ pending }: { pending: Pending }) {
  return (
    <>
      <UserBubble text={pending.user} />
      <AssistantFrame>
        <ToolChips tools={pending.tools} />
        {pending.error ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <AlertTriangle className="size-4 text-destructive" />
            {pending.error}
          </p>
        ) : pending.text ? (
          <Markdown>{pending.text}</Markdown>
        ) : (
          <p
            className="flex items-center gap-2 text-sm text-muted-foreground"
            role="status"
          >
            {pending.tools.some((t) => t.state === "running") ? (
              <Search className="size-3.5 animate-pulse" />
            ) : (
              <Loader2 className="size-3.5 animate-spin" />
            )}
            {pending.thinking ? "Thinking…" : "Writing…"}
          </p>
        )}
      </AssistantFrame>
    </>
  )
}
