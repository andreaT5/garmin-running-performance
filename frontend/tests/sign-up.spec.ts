import { expect, type Page, test } from "@playwright/test"

import { randomEmail, randomPassword } from "./utils/random"

test.use({ storageState: { cookies: [], origins: [] } })

// ---------------------------------------------------------------------------
// Default: sign-up is closed, an administrator creates accounts
// ---------------------------------------------------------------------------

test.describe("Closed registration (default)", () => {
  test("Sign-up page sends visitors to the login page", async ({ page }) => {
    await page.goto("/signup")
    await expect(page).toHaveURL(/\/login$/)
    await expect(
      page.getByText("No account yet? Ask an administrator to create one."),
    ).toBeVisible()
    await expect(page.getByRole("link", { name: "Sign up" })).toHaveCount(0)
  })

  test("The API refuses self sign-up", async ({ request }) => {
    const r = await request.post(
      `${process.env.VITE_API_URL}/api/v1/users/signup`,
      { data: { email: randomEmail(), password: randomPassword() } },
    )
    expect(r.status()).toBe(403)
  })
})

// ---------------------------------------------------------------------------
// USERS_OPEN_REGISTRATION=true (mocked in the browser)
// ---------------------------------------------------------------------------

const fillForm = async (
  page: Page,
  full_name: string,
  email: string,
  password: string,
  confirm_password: string,
) => {
  await page.getByTestId("full-name-input").fill(full_name)
  await page.getByTestId("email-input").fill(email)
  await page.getByTestId("password-input").fill(password)
  await page.getByTestId("confirm-password-input").fill(confirm_password)
}

const verifyInput = async (page: Page, testId: string) => {
  const input = page.getByTestId(testId)
  await expect(input).toBeVisible()
  await expect(input).toHaveText("")
  await expect(input).toBeEditable()
}

test.describe("Open registration", () => {
  const registered = new Set<string>()

  test.beforeEach(async ({ page }) => {
    await page.route("**/api/v1/utils/config/", (route) =>
      route.fulfill({ json: { open_registration: true } }),
    )
    await page.route("**/api/v1/users/signup", (route) => {
      const { email, full_name } = route.request().postDataJSON()
      if (registered.has(email))
        return route.fulfill({
          status: 400,
          json: {
            detail: "The user with this email already exists in the system",
          },
        })
      registered.add(email)
      return route.fulfill({
        json: {
          id: crypto.randomUUID(),
          email,
          full_name,
          is_active: true,
          is_superuser: false,
          tenant_id: crypto.randomUUID(),
          created_at: new Date().toISOString(),
        },
      })
    })
  })

  test("Login page links to sign-up", async ({ page }) => {
    await page.goto("/login")
    await page.getByRole("link", { name: "Sign up" }).click()
    await expect(page).toHaveURL(/\/signup$/)
  })

  test("Inputs are visible, empty and editable", async ({ page }) => {
    await page.goto("/signup")

    await verifyInput(page, "full-name-input")
    await verifyInput(page, "email-input")
    await verifyInput(page, "password-input")
    await verifyInput(page, "confirm-password-input")
    await expect(page.getByRole("button", { name: "Sign Up" })).toBeVisible()
    await expect(page.getByRole("link", { name: "Log In" })).toBeVisible()
  })

  test("Sign up with valid name, email, and password", async ({ page }) => {
    await page.goto("/signup")
    await fillForm(
      page,
      "Test User",
      randomEmail(),
      "a-good-pass",
      "a-good-pass",
    )
    await page.getByRole("button", { name: "Sign Up" }).click()
    await expect(page).toHaveURL(/\/login$/)
  })

  test("Sign up with existing email", async ({ page }) => {
    const email = randomEmail()
    const password = randomPassword()

    await page.goto("/signup")
    await fillForm(page, "Test User", email, password, password)
    await page.getByRole("button", { name: "Sign Up" }).click()
    await expect(page).toHaveURL(/\/login$/)

    await page.goto("/signup")
    await fillForm(page, "Test User", email, password, password)
    await page.getByRole("button", { name: "Sign Up" }).click()
    await expect(
      page.getByText("The user with this email already exists in the system"),
    ).toBeVisible()
  })

  const invalid: [string, [string, string, string, string], string][] = [
    [
      "invalid email",
      ["Playwright Test", "invalid-email", "changethis", "changethis"],
      "Invalid email address",
    ],
    [
      "weak password",
      ["Test User", "weak@example.com", "weak", "weak"],
      "Password must be at least 8 characters",
    ],
    [
      "mismatched passwords",
      ["Test User", "mm@example.com", "password-one", "password-two"],
      "The passwords don't match",
    ],
    [
      "missing full name",
      ["", "nofn@example.com", "password-one", "password-one"],
      "Full Name is required",
    ],
    [
      "missing email",
      ["Test User", "", "password-one", "password-one"],
      "Invalid email address",
    ],
    [
      "missing password",
      ["", "np@example.com", "", ""],
      "Password is required",
    ],
  ]
  for (const [name, values, message] of invalid) {
    test(`Sign up with ${name}`, async ({ page }) => {
      await page.goto("/signup")
      await fillForm(page, ...values)
      await page.getByRole("button", { name: "Sign Up" }).click()
      await expect(page.getByText(message)).toBeVisible()
    })
  }
})
