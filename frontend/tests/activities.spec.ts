import path from "node:path"
import { fileURLToPath } from "node:url"

import { expect, test } from "@playwright/test"

import { createUser } from "./utils/privateApi.ts"
import { randomEmail, randomPassword } from "./utils/random"
import { logInUser } from "./utils/user"

const fixtures = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  "fixtures",
)
const fixture = path.join(fixtures, "synthetic-run.tcx")
// Nested-zip layout of a real "Export your data" archive, synthetic content:
// 2 runs, 1 ride, 1 monitoring file and a wellness JSON
const garminExport = path.join(fixtures, "garmin-export-synthetic.zip")

// Each test runs as a fresh athlete so uploads never collide (and to verify
// tenant isolation: a new user must start with an empty dashboard).
test.use({ storageState: { cookies: [], origins: [] } })

test.beforeEach(async ({ page }) => {
  const email = randomEmail()
  const password = randomPassword()
  await createUser({ email, password })
  await logInUser(page, email, password)
})

test("New athlete sees the onboarding dashboard", async ({ page }) => {
  await expect(page.getByText("Upload your first runs")).toBeVisible()
})

test("Upload a TCX file and open its telemetry", async ({ page }) => {
  await page.goto("/activities")
  await expect(page.getByText("No runs yet")).toBeVisible()

  await page.getByRole("button", { name: "Upload runs" }).first().click()
  await page.getByTestId("upload-input").setInputFiles(fixture)
  await expect(page.getByText("1 new · 0 duplicates · 0 errors")).toBeVisible()

  await page.getByRole("link", { name: "Open" }).click()
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Run")
  await expect(page.getByText("Sector analysis")).toBeVisible()
  await expect(page.getByRole("tab", { name: /Laps/ })).toBeVisible()
  await expect(
    page.getByRole("img", { name: /Stacked telemetry channels/ }),
  ).toBeVisible()
})

test("Uploading the same file twice is detected as duplicate", async ({
  page,
}) => {
  await page.goto("/activities")
  await page.getByRole("button", { name: "Upload runs" }).first().click()
  const input = page.getByTestId("upload-input")
  await input.setInputFiles(fixture)
  await expect(page.getByText("1 new · 0 duplicates · 0 errors")).toBeVisible()
  await input.setInputFiles(fixture)
  await expect(page.getByText("1 new · 1 duplicates · 0 errors")).toBeVisible()
})

test("Analytics pages render for a new athlete", async ({ page }) => {
  for (const [url, heading] of [
    ["/trends", "Trends"],
    ["/records", "Records & performance"],
    ["/goals", "Goals"],
    ["/compare", "Compare runs"],
  ]) {
    await page.goto(url)
    await expect(page.getByRole("heading", { name: heading })).toBeVisible()
  }
})

test("Import a full Garmin export: only runs leave the browser", async ({
  page,
}) => {
  const uploaded: string[] = []
  await page.route("**/activities/upload", async (route) => {
    uploaded.push(route.request().postDataBuffer()?.toString("latin1") ?? "")
    await route.continue()
  })
  await page.goto("/activities")
  await page.getByRole("button", { name: "Upload runs" }).first().click()
  await page.getByTestId("upload-input").setInputFiles(garminExport)

  const panel = page.getByTestId("garmin-export")
  await expect(panel).toContainText("2 runs found among 4 files")
  await expect(panel).toContainText(
    "1 other-sport activities and 1 health/wellness files stayed on this device",
  )
  await expect(page.getByText("2 new · 0 duplicates · 0 errors")).toBeVisible()
  // Account e-mail prefixes are stripped from the exported file names
  await expect(page.getByText("garmin-1000001.fit")).toBeVisible()
  await expect(page.getByRole("dialog")).not.toContainText("@example.com")

  expect(uploaded).toHaveLength(2)
  // Guard against a vacuous check: the multipart bodies were really captured
  expect(uploaded.join("")).toContain('filename="garmin-100000')
  for (const body of uploaded) {
    expect(body).not.toContain("sleepData")
    expect(body).not.toContain("@example.com")
  }

  // The dialog ignores Escape while it still recalculates thresholds after
  // the uploads: wait until it is idle
  await expect(
    page.getByRole("button", { name: /Uploading…|Recalculating…/ }),
  ).toHaveCount(0)
  await page.keyboard.press("Escape")
  await expect(page.getByRole("dialog")).toHaveCount(0)
  await expect(page.getByRole("link", { name: /Run/ }).first()).toBeVisible()
  await expect(page.getByRole("row")).toHaveCount(3) // header + 2 runs
})
