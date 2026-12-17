import { expect, type Page, type Route, test } from "@playwright/test"

import { createUser } from "./utils/privateApi.ts"
import { randomEmail, randomPassword } from "./utils/random"
import { logInUser } from "./utils/user"

test.use({ storageState: { cookies: [], origins: [] } })

test.beforeEach(async ({ page }) => {
  const email = randomEmail()
  const password = randomPassword()
  await createUser({ email, password })
  await logInUser(page, email, password)
})

test("Coach is optional: explains how to enable it", async ({ page }) => {
  // The e2e backend runs without AI_API_KEY
  await page.goto("/coach")
  await expect(page.getByRole("heading", { name: "AI coach" })).toBeVisible()
  await expect(page.getByText("The AI coach is optional and off")).toBeVisible()
  await expect(page.getByText("AI_API_KEY")).toBeVisible()
})

// ---------------------------------------------------------------------------
// Enabled coach, with the API mocked in the browser (no API key needed)
// ---------------------------------------------------------------------------

interface Thread {
  id: string
  title: string
  activity_id: string | null
  created_at: string
  updated_at: string
  messages: Record<string, unknown>[]
}

const REPLY = [
  "Your **easy runs** are well controlled. Next week:\n\n",
  "| Day | Session |\n|---|---|\n| Tue | Tempo 3×8 min |\n| Sun | Long run 18 km |\n\n",
  "<img src=x onerror=alert(1)> stays text.",
]

function sse(events: [string, unknown][]) {
  return events
    .map(
      ([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`,
    )
    .join("")
}

async function mockCoach(page: Page, opts: { quotaExceeded?: boolean } = {}) {
  const threads: Thread[] = []
  const now = new Date().toISOString()
  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({
      status,
      contentType: "application/json",
      body: JSON.stringify(body),
    })

  await page.route("**/api/v1/coach/**", async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname.replace(/^.*\/api\/v1\/coach/, "")
    if (path === "/status") {
      return json(route, {
        enabled: true,
        provider: "Mistral AI",
        model: "mistral-small-2603",
        daily_limit: 40,
        used_today: threads.length,
      })
    }
    if (path === "/threads" && req.method() === "GET") {
      const data = threads.map(({ messages: _, ...t }) => t)
      return json(route, { data, count: data.length })
    }
    if (path === "/threads" && req.method() === "POST") {
      const t: Thread = {
        id: crypto.randomUUID(),
        title: "New conversation",
        activity_id: null,
        created_at: now,
        updated_at: now,
        messages: [],
      }
      threads.unshift(t)
      const { messages: _, ...pub } = t
      return json(route, pub)
    }
    const m = path.match(/^\/threads\/([^/]+)(\/messages)?$/)
    const thread = threads.find((t) => t.id === m?.[1])
    if (!m || !thread) return json(route, { detail: "Not found" }, 404)
    if (!m[2]) return json(route, thread)

    if (opts.quotaExceeded) {
      return json(
        route,
        { detail: "Daily coach limit reached (40 messages per 24 h)." },
        429,
      )
    }
    const question = JSON.parse(req.postData() ?? "{}").content as string
    thread.title = question.slice(0, 80)
    const text = REPLY.join("")
    thread.messages.push(
      {
        id: crypto.randomUUID(),
        role: "user",
        text: question,
        status: "ok",
        tools_used: [],
        created_at: now,
      },
      {
        id: crypto.randomUUID(),
        role: "assistant",
        text,
        status: "ok",
        tools_used: ["get_athlete_snapshot", "get_training_trends"],
        model: "mistral-small-2603",
        created_at: now,
      },
    )
    return route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: sse([
        ["start", { thread_id: thread.id, title: thread.title }],
        ["status", { state: "thinking" }],
        [
          "tool",
          {
            name: "get_athlete_snapshot",
            label: "Reading your current fitness",
            state: "running",
          },
        ],
        [
          "tool",
          {
            name: "get_athlete_snapshot",
            label: "Reading your current fitness",
            state: "done",
          },
        ],
        [
          "tool",
          {
            name: "get_training_trends",
            label: "Checking your training trends",
            state: "running",
          },
        ],
        [
          "tool",
          {
            name: "get_training_trends",
            label: "Checking your training trends",
            state: "done",
          },
        ],
        ...REPLY.map((t) => ["delta", { text: t }] as [string, unknown]),
        [
          "done",
          {
            message_id: "m1",
            status: "ok",
            text,
            tools_used: ["get_athlete_snapshot", "get_training_trends"],
            model: "mistral-small-2603",
            usage: { input_tokens: 1, output_tokens: 1, cached_tokens: 0 },
          },
        ],
      ]),
    })
  })
}

test("Chat with the coach: streamed answer, data chips and markdown", async ({
  page,
}) => {
  await mockCoach(page)
  await page.goto("/coach")
  await page.getByRole("button", { name: "Plan my next week" }).click()

  const chat = page.getByTestId("coach-chat")
  await expect(chat.getByText("Plan my next 7 days of running")).toBeVisible()
  await expect(chat.getByRole("cell", { name: "Tempo 3×8 min" })).toBeVisible()
  await expect(chat.getByText("easy runs")).toHaveCSS("font-weight", "600")
  await expect(
    chat.getByRole("listitem").filter({ hasText: "Current fitness" }),
  ).toBeVisible()
  await expect(
    chat.getByRole("listitem").filter({ hasText: "Training trends" }),
  ).toBeVisible()
  // Model output is rendered as text, never as HTML
  await expect(chat.locator("img")).toHaveCount(0)
  await expect(chat.getByText("stays text")).toBeVisible()

  await expect(page).toHaveURL(/thread=/)
  // The disclaimer names the configured provider
  await expect(page.getByText(/are sent to Mistral AI\./)).toBeVisible()
  await expect(
    page.getByRole("button", { name: /^Plan my next 7 days/ }),
  ).toBeVisible()
  await expect(chat.getByText("39 of 40 messages left today")).toBeVisible()
})

test("Coach errors keep the draft and explain why", async ({ page }) => {
  await mockCoach(page, { quotaExceeded: true })
  await page.goto("/coach")
  const box = page.getByRole("textbox", { name: "Message the coach" })
  await box.fill("How was my week?")
  await box.press("Enter")
  await expect(page.getByRole("alert")).toContainText(
    "Daily coach limit reached",
  )
  await expect(box).toHaveValue("How was my week?")
})
