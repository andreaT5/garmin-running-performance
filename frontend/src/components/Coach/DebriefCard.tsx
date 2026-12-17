import { useQuery } from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"
import { ExternalLink, Sparkles } from "lucide-react"
import { lazy, Suspense, useState } from "react"

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { coachStatusQuery, coachThreadsQuery } from "@/hooks/queries"

// Markdown rendering is only downloaded when the coach is enabled
const CoachChat = lazy(() =>
  import("@/components/Coach/CoachChat").then((m) => ({
    default: m.CoachChat,
  })),
)

const DEBRIEF = [
  {
    label: "Debrief this run",
    prompt:
      "Debrief this run: how did it go compared with my usual runs of this type, what went well, what should I improve, and what does it mean for my next sessions?",
  },
  {
    label: "Was the intensity right?",
    prompt:
      "Was the intensity of this run right for its purpose? Check heart-rate and pace zones, laps and decoupling.",
  },
]

/** AI debrief of one run; renders nothing when the coach is disabled. */
export function DebriefCard({ activityId }: { activityId: string }) {
  const { data: status } = useQuery(coachStatusQuery())
  const { data: threads } = useQuery({
    ...coachThreadsQuery(activityId),
    enabled: !!status?.enabled,
  })
  const [created, setCreated] = useState<string | null>(null)
  if (!status?.enabled || !threads) return null
  const threadId = created ?? threads.data[0]?.id ?? null

  return (
    <Card data-testid="coach-debrief">
      <CardHeader className="flex-row items-center justify-between gap-2 pb-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <Sparkles className="size-4 text-primary" /> AI coach debrief
        </CardTitle>
        {threadId && (
          <Link
            to="/coach"
            search={{ thread: threadId }}
            className="flex items-center gap-1 text-xs text-primary underline-offset-2 hover:underline"
          >
            Continue in Coach <ExternalLink className="size-3" />
          </Link>
        )}
      </CardHeader>
      <CardContent className="flex flex-col">
        <Suspense fallback={<Skeleton className="h-16" />}>
          <CoachChat
            compact
            threadId={threadId}
            activityId={activityId}
            suggestions={DEBRIEF}
            onThreadCreated={setCreated}
          />
        </Suspense>
      </CardContent>
    </Card>
  )
}
