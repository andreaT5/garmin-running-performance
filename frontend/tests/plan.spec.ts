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

test("Training plans are optional: explains how to enable them", async ({
  page,
}) => {
  // The e2e backend runs without AI_API_KEY
  await page.getByRole("link", { name: "Plan" }).click()
  await expect(page).toHaveURL(/\/plan$/)
  await expect(
    page.getByText("AI training plans is optional and off"),
  ).toBeVisible()
  await expect(page.getByText("AI_API_KEY")).toBeVisible()
})

// ---------------------------------------------------------------------------
// Enabled planner, with the plan API mocked in the browser
// ---------------------------------------------------------------------------

const DAY = 864e5

function iso(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`
}

function addDays(d: Date, n: number): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n)
}

const now = new Date()
const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
const thisMonday = addDays(today, -((today.getDay() + 6) % 7))
const lastMonday = addDays(thisMonday, -7)
const raceDay = addDays(thisMonday, 13) // Sunday of next week

function workout(day: Date, type: string, title: string, km: number) {
  const date = iso(day)
  const status =
    day < today
      ? date === iso(addDays(lastMonday, 3))
        ? "missed"
        : "done"
      : date === iso(today)
        ? "today"
        : "upcoming"
  return {
    date,
    type,
    title,
    description: `${title}: warm up 10 minutes, then steady.`,
    distance_km: km,
    duration_min: null,
    target_pace: type === "tempo" ? "4:55/km" : "5:50-6:10/km",
    target_hr: "Z2" as string | null,
    key: type !== "easy",
    steps:
      type === "tempo"
        ? [
            { reps: 1, steps: [{ kind: "warmup", duration_min: 10 }] },
            {
              reps: 3,
              steps: [
                { kind: "run", duration_min: 8, target_pace: "4:50-5:00/km" },
                { kind: "recovery", duration_min: 1.5 },
              ],
            },
            { reps: 1, steps: [{ kind: "cooldown", distance_km: 0.8 }] },
          ]
        : [],
    status,
    activities: [],
  }
}

function week(index: number, monday: Date, longKm: number) {
  const race = index === 3
  const workouts = [
    workout(addDays(monday, 1), "easy", "Easy 6 km", 6),
    workout(addDays(monday, 3), "tempo", "Tempo 3×8 min", 8),
    race
      ? workout(raceDay, "race", "Race day", 21.1)
      : workout(addDays(monday, 6), "long", `Long run ${longKm} km`, longKm),
  ]
  return {
    index,
    start_date: iso(monday),
    end_date: iso(addDays(monday, 6)),
    phase: race ? "race" : index === 2 ? "taper" : "peak",
    focus: race ? "Arrive fresh." : "Keep the easy days easy.",
    planned_km: workouts.reduce((s, w) => s + w.distance_km, 0),
    actual_km: index === 1 ? 20 : 0,
    is_current: index === 2,
    workouts,
    extra_activities: [],
  }
}

function revision(n: number, kind: string, status: string) {
  return {
    id: `rev-${n}`,
    number: n,
    kind,
    status,
    summary: "Ease the long run after a missed tempo.",
    changes: kind === "review" ? ["Sunday long run shortened to 12 km."] : [],
    warnings: [],
    review_week_start: kind === "review" ? iso(lastMonday) : null,
    athlete_note: null,
    model: "mistral-large-4-0",
    created_at: new Date(Date.now() - n * DAY).toISOString(),
  }
}

function makePlan(longKm = 14) {
  return {
    id: "plan-1",
    title: "City Half in 3 weeks",
    status: "active",
    goal_id: "goal-1",
    race_name: "City Half",
    race_distance_m: 21097.5,
    race_date: iso(raceDay),
    target_time_s: 6900,
    start_date: iso(lastMonday),
    created_at: lastMonday.toISOString(),
    days_per_week: 3,
    run_days: [1, 3, 6],
    ambition: "balanced",
    long_run_day: 6,
    notes: null,
    language: "en",
    summary: "## Approach\nThree **quality** weeks, then a taper.",
    weeks: [
      week(1, lastMonday, 16),
      week(2, thisMonday, longKm),
      week(3, addDays(thisMonday, 7), 0),
    ],
    active_revision: revision(1, "initial", "active"),
    proposal: null as unknown,
    history: [revision(1, "initial", "active")],
    compliance: {
      planned_sessions: 3,
      done_sessions: 2,
      planned_km: 30,
      actual_km: 20,
    },
    review_due_week: iso(lastMonday) as string | null,
    predicted_time_s: 7020,
    role: "owner",
    partner: null as unknown,
    pace_factor: null as number | null,
  }
}

const GIORGIA = {
  name: "Giorgia",
  status: "active",
  role: "partner",
  done_sessions: 1,
  planned_sessions: 2,
}

/** The plan as the partner sees it after joining: paces scaled for them. */
function sharedPlan() {
  const plan = makePlan()
  plan.role = "partner"
  plan.partner = { ...GIORGIA, name: "Andrea", role: "owner" }
  plan.pace_factor = 0.9
  plan.review_due_week = null
  for (const w of plan.weeks)
    w.workouts = w.workouts.map((x) => ({
      ...x,
      target_hr: null,
      partner_status:
        x.status === "today" || x.status === "upcoming" ? x.status : "done",
    })) as typeof w.workouts
  return plan
}

function sse(events: [string, unknown][]) {
  return events
    .map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`)
    .join("")
}

const JOB_EVENTS: [string, unknown][] = [
  ["start", { job_id: "job-1" }],
  ["status", { stage: "reading", message: "Reading" }],
  ["status", { stage: "designing", message: "Designing" }],
  ["progress", { weeks_done: 1, weeks_total: 3 }],
  ["progress", { weeks_done: 3, weeks_total: 3 }],
  ["status", { stage: "saving", message: "Saving" }],
  ["done", { plan_id: "plan-1" }],
]

async function mockPlans(
  page: Page,
  initial: ReturnType<typeof makePlan> | null,
) {
  const state = {
    plan: initial,
    created: null as unknown,
    downloads: [] as string[],
    invitations: [] as unknown[],
    invited: null as unknown,
  }
  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({ status, json: body })
  const summary = (p: ReturnType<typeof makePlan>) => {
    const { weeks: _w, history: _h, ...rest } = p
    return rest
  }
  await page.route("**/api/v1/plans**", async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname.replace(/^.*\/api\/v1\/plans/, "")
    const method = req.method()
    if (path === "/status")
      return json(route, {
        enabled: true,
        provider: "Mistral AI",
        model: "mistral-large-4-0",
        daily_limit: 10,
        used_today: 0,
        running_job: null,
      })
    if (path === "/invitations")
      return json(route, {
        data: state.invitations,
        count: state.invitations.length,
      })
    if (path === "/plan-9/partner/accept" && method === "POST") {
      state.invitations = []
      state.plan = sharedPlan()
      return route.fulfill({
        contentType: "text/event-stream",
        body: sse(JOB_EVENTS),
      })
    }
    if (path === "/" && method === "GET")
      return json(route, {
        data: state.plan ? [summary(state.plan)] : [],
        count: state.plan ? 1 : 0,
      })
    if (path === "/" && method === "POST") {
      state.created = req.postDataJSON()
      state.plan = makePlan()
      state.plan.review_due_week = null
      return route.fulfill({
        contentType: "text/event-stream",
        body: sse(JOB_EVENTS),
      })
    }
    if (!state.plan) return json(route, { detail: "Plan not found" }, 404)
    if (path === "/plan-1") return json(route, state.plan)
    if (path === "/plan-1/partner" && method === "POST") {
      state.invited = req.postDataJSON()
      state.plan = {
        ...state.plan,
        partner: { ...GIORGIA, status: "invited", done_sessions: 0 },
      }
      return json(route, state.plan)
    }
    if (path === "/plan-1/partner" && method === "DELETE") {
      state.plan = { ...state.plan, partner: null }
      return json(route, { message: "The plan is no longer shared" })
    }
    const fit = path.match(/^\/plan-1\/workouts\/([\d-]+)\/fit$/)
    if (fit) {
      state.downloads.push(fit[1])
      return route.fulfill({
        contentType: "application/vnd.ant.fit",
        headers: {
          "content-disposition": `attachment; filename="${fit[1]}-tempo.fit"`,
          // As the backend's CORS settings do
          "access-control-expose-headers": "Content-Disposition",
        },
        body: Buffer.from([14, 16, 0, 0]),
      })
    }
    if (path === "/plan-1/review" && method === "POST") {
      const proposal = {
        ...revision(2, "review", "proposed"),
        diff: [
          {
            date: iso(addDays(thisMonday, 6)),
            kind: "changed",
            before: state.plan.weeks[1].workouts[2],
            after: {
              ...state.plan.weeks[1].workouts[2],
              title: "Long run 12 km",
              distance_km: 12,
            },
          },
        ],
      }
      state.plan = { ...state.plan, proposal, review_due_week: null }
      return route.fulfill({
        contentType: "text/event-stream",
        body: sse([
          ["start", { job_id: "job-2" }],
          ["status", { stage: "reviewing", message: "Reviewing" }],
          ["done", { plan_id: "plan-1" }],
        ]),
      })
    }
    if (path === "/plan-1/revisions/rev-2/accept" && method === "POST") {
      const accepted = makePlan(12)
      accepted.review_due_week = null
      accepted.active_revision = revision(2, "review", "active")
      accepted.history = [
        revision(2, "review", "active"),
        revision(1, "initial", "superseded"),
      ]
      state.plan = accepted
      return json(route, accepted)
    }
    return json(route, { detail: "Not found" }, 404)
  })
  return state
}

test("Create a plan: wizard, live progress, calendar", async ({ page }) => {
  const state = await mockPlans(page, null)
  await page.goto("/plan")
  await expect(page.getByText("Build your plan")).toBeVisible()

  await page.getByLabel("Race name").fill("City Half")
  await page.getByLabel("Target time").fill("1:55:00")
  // Two days a week is little for a half marathon: the wizard says so
  await expect(page.getByTestId("few-days-warning")).toHaveCount(0)
  await page.getByRole("button", { name: "Thursday" }).click()
  await expect(page.getByTestId("few-days-warning")).toBeVisible()
  await page.getByRole("button", { name: "Thursday" }).click()
  await expect(page.getByTestId("few-days-warning")).toHaveCount(0)
  await page.getByRole("button", { name: "Saturday" }).click()
  await expect(page.getByText("4 days a week")).toBeVisible()
  await page.getByLabel("Weight (kg)").fill("72")
  await page.getByLabel("Height (cm)").fill("178")
  await page.getByLabel("Birth year").fill("1990")
  // How hard: balanced unless the athlete picks another
  const pace = page.getByRole("radiogroup", { name: "How hard" })
  await expect(pace.getByRole("radio", { name: /^Balanced/ })).toBeChecked()
  await pace.getByText("Ambitious", { exact: true }).click()
  await expect(pace.getByRole("radio", { name: /Ambitious/ })).toBeChecked()
  await page.getByRole("button", { name: "Create my plan" }).click()

  await expect(page.getByTestId("plan-screen")).toBeVisible()
  expect(state.created).toMatchObject({
    run_days: [1, 3, 5, 6],
    long_run_day: 6,
    ambition: "ambitious",
    race: {
      name: "City Half",
      distance_m: 21097.5,
      target_time_s: 6900,
    },
  })
  // Weight and height went to the (real) athlete profile
  await page.goto("/settings?tab=athlete")
  await expect(page.getByLabel("Weight")).toHaveValue("72")

  await page.goto("/plan")
  // The calendar: every week, a block a workout
  const blocks = page.getByTestId("plan-blocks")
  await expect(blocks.locator("[data-current]")).toContainText("Week 2")
  await expect(
    blocks.getByRole("button", { name: "Long run 16 km, 16 km, done" }),
  ).toBeVisible()
  await expect(
    blocks.getByRole("button", { name: "Tempo 3×8 min, 8 km, missed" }),
  ).toBeVisible()
  await expect(
    blocks.getByRole("button", { name: /^Race day, 21\.1 km/ }),
  ).toBeVisible()
  await expect(blocks.getByTestId("plan-block")).toHaveCount(9)
  const tempoDay = iso(addDays(thisMonday, 3))
  await blocks.locator(`[data-date="${tempoDay}"]`).getByRole("button").click()
  const dialog = page.getByRole("dialog")
  await expect(dialog.getByText("4:55/km")).toBeVisible()
  await expect(dialog.getByText("warm up 10 minutes")).toBeVisible()
  // The structure the watch will follow
  const steps = dialog.getByRole("list", { name: "Workout steps" })
  await expect(steps).toContainText("Warm-up 10 min")
  await expect(steps).toContainText("3 ×")
  await expect(steps).toContainText("Run 8 min @ 4:50-5:00/km")
  await expect(steps).toContainText("Recovery 1.5 min")
  await expect(steps).toContainText("Cool-down 800 m")
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    dialog.getByRole("button", { name: "Download for Garmin (.fit)" }).click(),
  ])
  expect(download.suggestedFilename()).toBe(`${tempoDay}-tempo.fit`)
  expect(state.downloads).toEqual([tempoDay])
  await page.keyboard.press("Escape")
  await expect(dialog).toHaveCount(0)

  // The pace is shown, and can be changed when rebuilding the plan
  await expect(page.getByTestId("plan-ambition")).toHaveText("Balanced")
  await page.getByRole("button", { name: "Change days or pace" }).click()
  await expect(dialog.getByRole("radio", { name: /^Balanced/ })).toBeChecked()
  await page.keyboard.press("Escape")
  await expect(dialog).toHaveCount(0)

  // The detailed weeks
  await page.getByRole("tab", { name: "Weeks" }).click()
  const calendar = page.getByTestId("plan-calendar")
  const current = calendar.locator("[data-current]")
  await expect(current.getByText("This week")).toBeVisible()
  await expect(current.getByText("Long run 14 km")).toBeVisible()
  // Past weeks fold away
  await expect(calendar.getByText("Long run 16 km")).toHaveCount(0)
  await calendar.getByRole("button", { name: "Show 1 past week" }).click()
  await expect(calendar.getByText("Long run 16 km")).toBeVisible()

  await page.getByRole("tab", { name: "Approach" }).click()
  const check = page.getByTestId("plan-check")
  await expect(check).toContainText("Longest run: 16 km")
  await expect(check).toContainText("Runs a week: 3")
  await expect(check).toContainText("Taper: 14 days")
  await expect(check.locator("[data-level=warn]")).toHaveCount(0)
  await expect(page.getByText("quality")).toHaveCSS("font-weight", "600")
})

test("Weekly review: proposal with a diff, accepted", async ({ page }) => {
  await mockPlans(page, makePlan())
  await page.goto("/plan")

  const prompt = page.getByTestId("review-prompt")
  await expect(
    prompt.getByText(/is done: time for the weekly review/),
  ).toBeVisible()
  await prompt.getByLabel("How did it feel? (optional)").fill("Calf tight")
  await prompt.getByRole("button", { name: "Review my week" }).click()

  const proposal = page.getByTestId("plan-proposal")
  await expect(proposal.getByText("Ease the long run")).toBeVisible()
  await expect(proposal.getByText("→ Long run 12 km")).toBeVisible()
  await proposal.getByRole("button", { name: "Accept changes" }).click()

  await expect(page.getByText("The plan was updated")).toBeVisible()
  await expect(proposal).toHaveCount(0)
  await expect(
    page
      .getByTestId("plan-blocks")
      .getByRole("button", { name: /^Long run 12 km, 12 km/ }),
  ).toBeVisible()
  await page.getByRole("tab", { name: "History" }).click()
  await expect(
    page.getByText("Sunday long run shortened to 12 km."),
  ).toBeVisible()
})

test("Share a plan: invite a partner, their sessions, both accept changes", async ({
  page,
}) => {
  const state = await mockPlans(page, makePlan())
  await page.goto("/plan")
  const bar = page.getByTestId("plan-partner")
  await expect(bar).toContainText("Share this plan with a running partner")
  await bar.getByRole("button", { name: "Invite a partner" }).click()
  const dialog = page.getByRole("dialog")
  await expect(dialog.getByText(/built for the weaker of you/)).toBeVisible()
  await dialog.getByLabel("Their email").fill("giorgia@example.com")
  await dialog.getByRole("button", { name: "Send invitation" }).click()
  await expect(bar).toContainText("Invitation sent to Giorgia")
  expect(state.invited).toEqual({ email: "giorgia@example.com" })

  // Giorgia accepted; a review proposal waits for her
  const shared = makePlan()
  shared.partner = GIORGIA
  for (const w of shared.weeks)
    w.workouts = w.workouts.map((x) => ({
      ...x,
      partner_status: x.status === "missed" ? "done" : x.status,
    })) as typeof w.workouts
  shared.review_due_week = null
  shared.proposal = {
    ...revision(2, "review", "proposed"),
    diff: [],
    approved_by_me: true,
    approved_by_partner: false,
    waiting_for: "Giorgia",
  }
  state.plan = shared
  await page.reload()
  await expect(bar).toContainText("Shared with Giorgia · 1 / 2 sessions done")
  const blocks = page.getByTestId("plan-blocks")
  // The tempo Thursday last week: missed by you, run by Giorgia
  await expect(
    blocks.getByRole("button", {
      name: "Tempo 3×8 min, 8 km, missed; Giorgia ran it",
    }),
  ).toBeVisible()
  await expect(blocks.getByTestId("partner-mark").first()).toBeVisible()
  await expect(page.getByLabel("Legend")).toContainText("Giorgia ran it")
  const proposal = page.getByTestId("plan-proposal")
  await expect(proposal.getByTestId("proposal-waiting")).toContainText(
    "They apply when Giorgia accepts them too",
  )
  await expect(
    proposal.getByRole("button", { name: "Accept changes" }),
  ).toHaveCount(0)

  // Stop sharing
  await bar.getByRole("button", { name: "Stop sharing" }).click()
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Stop sharing with Giorgia" })
    .click()
  await expect(bar).toContainText("Share this plan with a running partner")
})

test("Join a partner's plan from an invitation", async ({ page }) => {
  const state = await mockPlans(page, null)
  state.invitations = [
    {
      plan_id: "plan-9",
      title: "Spring Half",
      owner_name: "Andrea",
      race_name: "Spring Half",
      race_distance_m: 21097.5,
      race_date: iso(raceDay),
      run_days: [1, 3, 6],
      long_run_day: 6,
      ambition: "ambitious",
    },
  ]
  await page.goto("/plan")
  const invite = page.getByTestId("plan-invitation")
  await expect(invite).toContainText("Andrea invited you to train together")
  await expect(invite).toContainText("Tue, Thu, Sun · Ambitious")
  await expect(
    invite.getByText(/Your own active plan is archived/),
  ).toBeVisible()
  await invite
    .getByRole("button", { name: "Accept and rebuild the plan" })
    .click()

  await expect(page.getByTestId("plan-screen")).toBeVisible()
  await expect(invite).toHaveCount(0)
  const bar = page.getByTestId("plan-partner")
  await expect(bar).toContainText("Shared with Andrea (their plan)")
  await expect(bar).toContainText(
    "Tempo and interval paces are set for your fitness (10% faster than Andrea's)",
  )
  // Only the owner renames, archives or deletes; the partner can leave
  await expect(page.getByRole("button", { name: "Plan actions" })).toHaveCount(
    0,
  )
  await expect(bar.getByRole("button", { name: "Leave" })).toBeVisible()
})
