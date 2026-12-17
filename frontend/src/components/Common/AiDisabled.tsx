import { KeyRound, ShieldCheck, Sparkles } from "lucide-react"

import { Card, CardContent } from "@/components/ui/card"

const Env = ({ children }: { children: string }) => (
  <code className="rounded bg-muted px-1">{children}</code>
)

/** Shown by AI features (coach, training plans) when the server has no key. */
export function AiDisabled({ feature }: { feature: string }) {
  return (
    <Card data-testid="ai-disabled">
      <CardContent className="flex flex-col gap-4 py-2 text-sm">
        <div className="flex items-center gap-3">
          <div className="flex size-10 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <Sparkles className="size-5" />
          </div>
          <div>
            <p className="font-semibold">{feature} is optional and off</p>
            <p className="text-muted-foreground">
              Everything else in the app works without it.
            </p>
          </div>
        </div>
        <ul className="grid gap-3 sm:grid-cols-2">
          <li className="flex gap-2 rounded-lg border p-3">
            <KeyRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
            <span>
              To enable it, the server administrator sets <Env>AI_API_KEY</Env>{" "}
              (a Mistral key by default; any OpenAI-compatible provider works
              with <Env>AI_BASE_URL</Env> and <Env>AI_MODEL</Env>) and restarts
              the backend.
            </span>
          </li>
          <li className="flex gap-2 rounded-lg border p-3">
            <ShieldCheck className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
            <span>
              The AI only sees your own training summaries and body profile,
              never your GPS tracks or other athletes.
            </span>
          </li>
        </ul>
      </CardContent>
    </Card>
  )
}
