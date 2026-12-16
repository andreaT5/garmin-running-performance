import path from "node:path"
import { fileURLToPath } from "node:url"

import { expect, test } from "@playwright/test"

import { createUser } from "./utils/privateApi.ts"
import { randomEmail, randomPassword } from "./utils/random"
import { logInUser } from "./utils/user"

const fixture = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  "fixtures",
  "synthetic-run.tcx",
)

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

  await page.getByRole("button", { name: "Upload TCX" }).first().click()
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
  await page.getByRole("button", { name: "Upload TCX" }).first().click()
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
