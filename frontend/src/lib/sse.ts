/**
 * POST a JSON body and read the Server-Sent Events answer.
 *
 * `EventSource` cannot POST or send an Authorization header, so the stream is
 * read with `fetch`. HTTP errors (sent before the stream starts) become an
 * `ApiStreamError` with the backend's `detail` message.
 */
import { TZ } from "@/lib/format"

export class ApiStreamError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message)
  }
}

type OnEvent = (event: string, data: any) => void

function dispatch(raw: string, onEvent: OnEvent) {
  let event = "message"
  const data: string[] = []
  for (const line of raw.split(/\r?\n/)) {
    if (line.startsWith("event:")) event = line.slice(6).trim()
    else if (line.startsWith("data:"))
      data.push(line.slice(5).replace(/^ /, ""))
  }
  if (!data.length) return // comments / keep-alives
  onEvent(event, JSON.parse(data.join("\n")))
}

export async function postEventStream(
  path: string,
  body: unknown,
  onEvent: OnEvent,
  { signal, fallback }: { signal?: AbortSignal; fallback: string },
): Promise<void> {
  const base = import.meta.env.VITE_API_URL ?? ""
  const sep = path.includes("?") ? "&" : "?"
  const res = await fetch(
    `${base}/api/v1${path}${sep}tz=${encodeURIComponent(TZ)}`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        Authorization: `Bearer ${localStorage.getItem("access_token") ?? ""}`,
      },
      body: JSON.stringify(body),
      signal,
    },
  )
  if (!res.ok || !res.body) {
    let detail = `${fallback} (HTTP ${res.status})`
    try {
      const err = await res.json()
      if (typeof err?.detail === "string") detail = err.detail
      else if (Array.isArray(err?.detail) && err.detail[0]?.msg)
        detail = String(err.detail[0].msg)
    } catch {
      // keep the generic message
    }
    throw new ApiStreamError(detail, res.status)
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
      dispatch(buffer.slice(0, m.index), onEvent)
      buffer = buffer.slice(m.index + m[0].length)
    }
  }
  if (buffer.trim()) dispatch(buffer, onEvent)
}
