# Running Performance

[![Test Docker Compose](../../actions/workflows/test-docker-compose.yml/badge.svg)](../../actions/workflows/test-docker-compose.yml)
[![Test Backend](../../actions/workflows/test-backend.yml/badge.svg)](../../actions/workflows/test-backend.yml)
[![Playwright](../../actions/workflows/playwright.yml/badge.svg)](../../actions/workflows/playwright.yml)

A training-analysis platform for runners. Upload Garmin **TCX** or **FIT** files, or your **whole Garmin account export**, and dig into every session like race-car telemetry: stacked channels on a shared axis, a synced crosshair across charts and map, drag-to-zoom sector analysis, run-vs-run overlays, long-term trends, fitness/fatigue modelling, personal records, race predictions, coaching insights and goals. Optional AI features, an **AI coach** and **adaptive training plans** for a race, run on Mistral Large 4 by default (any OpenAI-compatible API works).

Multi-user and multi-tenant: every domain row carries a `tenant_id` and every query is scoped to it.

> All screenshots show a synthetic demo athlete.

![Dashboard](img/dashboard.png)

## Features

### Session analysis

- **Telemetry**: pace, GAP, heart rate, power, cadence, stride length, elevation and grade on stacked lanes that share one distance or time axis.
  - A single crosshair and tooltip cover every lane, with a live readout row above the chart.
  - Laps are shaded bands with boundary lines.
  - Smoothing presets: raw, 3, 5, 10 and 30 s.
- **Sector analysis**: drag across the traces (or use the slider, a lap, a km split or a best effort) to zoom. The selected range is compared with the whole run: pace, GAP, HR, power, cadence, gain/loss, grade and efficiency.
- **Map**: the route is coloured by deviation from the run's median (pace, GAP, HR, power, grade or cadence) on a diverging scale.
  - Hovering the map moves the telemetry crosshair and hovering the telemetry moves the map marker.
  - The selected sector is highlighted on the map.
- **Laps and km splits**: deviation bars against the average pace, plus GAP, HR, cadence, power and elevation for every lap.
- **Zones and decoupling**:
  - time in heart-rate, pace and power zones
  - aerobic decoupling (Pa:HR) and a GAP-vs-HR drift scatter
  - best efforts inside the run
- **Coaching insights**: rule-based findings with a severity, a reason and a recommendation.
  - Single runs: negative splits, cardiac drift, cadence, pacing variability, easy days run too hard.
  - Interval sessions: rep detection, fade or progression across reps, rep consistency and HR drift.

![Telemetry with synced crosshair](img/telemetry.png)

![Map coloured by pace, laps table](img/map-laps.png)

### Compare two runs

The two runs are aligned on distance:
- a **Δ-time lane** shows where B gained or lost time against A
- each channel then shows both runs as overlaid lines with one shared tooltip
- a summary table lists the B − A deltas

![Compare runs](img/compare.png)

### Trends and fitness

- Weekly or monthly buckets for:
  - volume by workout type and training load
  - pace & GAP, aerobic efficiency and heart rate
  - intensity distribution, cadence and stride length
  - longest run and VO₂max
- All of these charts share one synced tooltip.
- **Performance management chart**:
  - CTL (fitness), ATL (fatigue) and TSB (form) with interpretation bands
  - daily load
  - ACWR with a sweet-spot band (0.8–1.3) and a risk zone (above 1.5)
- A scatter of every run for a chosen metric, with a 42-day rolling median.
- A training calendar heatmap.

![Trends with synced tooltips](img/trends.png)

### Records and predictions

- **Personal bests** from 400 m to the marathon, found as the fastest segment inside any run (not just whole activities). Each one has a progression chart.
- **Mean-maximal pace and power curve** (5 s to 4 h) for three windows: all time, last 365 days and last 90 days.
- **Race predictions** from three independent models: Daniels VDOT, Riegel extrapolation and the VO₂max estimate.
- **Daniels training paces** for the current VDOT.

![Records](img/records.png)

### Goals

- **Volume targets**: distance, duration, number of runs and elevation, per week, month or year.
- **Race-time goals**: tracked against the predicted time.
- Each goal shows progress, a "where you should be today" tick, a projection and a status (on track, at risk, achieved).

![Goals](img/goals.png)

### Athlete profile and thresholds

- Thresholds: max/resting/threshold HR, threshold pace and critical power. Any value left empty is **estimated from your runs**; the UI shows each value's source (profile, estimated or default).
- HR zones based on % of max HR, heart-rate reserve or LTHR.
- Saving the profile recalculates zones, load, workout types and insights for the whole history. An upload that moves the estimated thresholds triggers the same recalculation once, at the end of the batch.

### Training plans (optional, AI)

- Pick a race (an existing race goal, or a new one: distance, date, target time prefilled from your current prediction), the days of the week you can run, your long-run day, **how hard** the plan should build (steady, balanced or ambitious) and anything the coach should know. Every plan is tied to a race goal.
- The AI designs a week-by-week calendar from the race, your availability, your last 8 weeks of training, your records and zones, and your **body**: weight and height (BMI), age and sex. Weight and height are required.
- The code, not the model, decides the shape of the plan: every week gets a phase, a volume target and a long-run distance, and the AI fills the weeks with workouts, paces and descriptions. The shape follows coaching practice and the evidence:
  - the long run starts from your longest recent run and builds to a distance that prepares for the race. **Steady** builds evenly over the whole plan, to 18 km for a half marathon (30 km for a marathon); **balanced** (the default) gets there in about 70% of the time, to 19 km (32 km); **ambitious** grows the long run as fast as the 10% single-run rule allows, to 21 km (34 km), then holds it, with bigger weeks and harder sessions. Beginners aim for 16 km whatever the choice;
  - if you have run every week for the last 4 weeks, balanced and ambitious plans skip the base phase and start with quality sessions in week 1 (steady keeps a short base). Every build and peak week has its quality sessions, and easy runs in those weeks are at least 5 km (except for beginners);
  - no single run is more than 10% longer than the longest run of the previous 30 days. In [Garmin-RUNSAFE](https://pmc.ncbi.nlm.nih.gov/articles/PMC12421110/) (5,205 runners, BJSM 2025), single sessions above that raised the overuse-injury rate, while week-to-week volume changes did not;
  - weekly volume grows by at most 10%, or 8% with BMI ≥ 25 or age ≥ 50, and 6% with BMI ≥ 30 or age ≥ 60, up to a peak that fits your running days;
  - a lighter week every 4 weeks, or every 3 with BMI ≥ 30 or age ≥ 50;
  - a taper of 10-14 days for a half marathon (one lighter week, then the race week), about 3 weeks for a marathon, and one or two quality sessions a week (one for beginners or 2-3 running days; two with 3 days on an ambitious plan: two quality sessions and the long run).
- Every answer is validated: right days, right dates, the race on race day, each week's volume and long run against its targets, quality sessions in build and peak weeks, easy runs of at least 5 km there, and the 30-day rule on every run. Problems go back to the model to fix (up to 3 attempts); anything still off is shown as a warning. The model also gets an honest comparison of your target time with your current prediction.
- The **plan check** (Approach tab) compares the finished plan with usual practice for the race: the longest run, runs per week, taper length, the biggest single-run jump and the biggest week. The wizard warns when fewer than 3 running days are chosen for a half marathon or a marathon.
- **Weekly review**: once a week is over, the plan page asks for a review, with an optional note ("calf tight", "busy week ahead"). The AI compares what you ran with the plan and proposes changes to the coming weeks. The proposal shows the calendar diff, and nothing changes until you accept it. Missed sessions are not piled back on, and progression is measured from what you really ran.
- **Change days or pace**: rebuild the rest of the plan around new running days or another ambition; days already past are kept.
- **Running partners**: share a plan with another athlete on the server, invited by email. When they accept, the rest of the plan is rebuilt for the weaker of the two in every respect: the lower recent volume, the shorter recent longest run (the 10% single-run rule holds for both), the higher BMI, the older age and the slower easy pace. Easy and long runs are at the slower partner's pace; tempo and interval paces, on screen and in the FIT files, are converted to each partner's fitness from the ratio of their predicted race times. Heart-rate targets are left out because zones are personal. Each partner sees whether the other ran a session, never the runs themselves. Either partner can ask for a review or a rebuild, and changes apply once both accept. Only the owner can rename, archive or delete the plan; the partner can leave it.
- The **Calendar** tab shows the whole plan at a glance: a row a week grouped by month, a coloured block a workout (taller for longer runs), done and missed sessions, today, and each week's planned and actual km. The **Weeks** tab has the details: phase, focus and every session as done, missed, today or upcoming, linked to the run that matched it. Plans are generated in the background: closing the page does not lose them.
- The AI coach can read your plan to answer questions about it.
- **Workouts on your Garmin watch**: every session downloads as a FIT workout file (a week at a time as a zip). Quality sessions keep their structure: warm-up, repeats of work and recovery, cool-down, each with its duration or distance and a pace (or heart-rate) range the watch alerts on. Easy and long runs become one step at the target pace. Connect the watch over USB and copy the `.fit` files into its `GARMIN/NewFiles` folder: they appear in the watch's workouts list (Training › Workouts on most models), named with their date. On a Mac, recent watches need [OpenMTP](https://openmtp.ganeshrvel.com) to browse the watch. Plans made before this feature export quality sessions as warm-up, main set and cool-down ended with the lap button; the weeks a review or a rebuild rewrites get the full structure.

### AI coach (optional)

- A chat page and a **debrief** on every run. It is off unless the server has an `AI_API_KEY`; the rest of the app does not depend on it.
- The coach answers from your data, not from generic advice: it calls read-only tools for your profile (age, weight, height, BMI), the current fitness/fatigue/form and zones, the list of runs, one run's laps, splits and zones, weekly/monthly trends, the PMC history, records and race predictions, goals and your training plan. The UI shows which data it looked at.
- It builds on the rule-based insights below (confirming, prioritising and turning them into concrete sessions with paces and HR ranges from your own zones), answers in the language you write in, and stays within safety limits: no training through pain, no extreme dieting advice.
- Tools run inside the athlete's tenant scope, so the model can only read that athlete's data. GPS tracks are never sent, only summaries.
- Answers stream live (Server-Sent Events). Conversations are stored per user and tenant.
- **Cost controls**: per-user daily limits (`COACH_DAILY_MESSAGES`, default 40; `PLAN_DAILY_GENERATIONS`, default 10 plans and reviews), a cap of 8 tool rounds per answer, and an append-only history that providers can cache.
- **Robustness**: failed, declined or cut-off turns are shown to the user but left out of the model's context. Optional request features a provider rejects (usage reports in streams, reasoning effort, strict JSON schemas) are dropped automatically, so switching provider needs no code change.

## Metrics

| Metric | How it is computed |
|---|---|
| GAP | Grade-adjusted pace from the smoothed elevation profile (energy-cost model) |
| Efficiency factor | GAP speed (m/min) ÷ average HR |
| Decoupling | Change in GAP-to-HR ratio between the first and second half |
| Training load | hrTSS from Banister TRIMP relative to an hour at threshold HR (falls back to pace-based TSS without HR) |
| CTL / ATL / TSB | 42-day and 7-day exponentially weighted load; TSB = CTL − ATL |
| ACWR | Acute (7 d) to chronic (28 d) load ratio |
| VDOT | Daniels–Gilbert from the best recent effort |
| VO₂max estimate | From GAP speed and the %HRR of steady runs |
| Workout type | Recovery, easy, long, tempo or intervals, from laps, GAP surges with recoveries, duration and intensity relative to threshold |

## Uploading data

- **Files**: `.tcx` or `.fit`, optionally gzipped (`.gz`), or a `.zip` of them, up to 50 MB each. FIT files are decoded with Garmin's official FIT SDK and go through the same analytics as TCX.
- **Whole history**: drop the ZIP of your Garmin account export (Garmin account → *Data Management* → *Export Your Data*). Exports hold every file your account ever synced, including sleep, HRV, ECG and wellness data, so the browser opens the archive itself and reads each FIT header locally. Only **running** activities are uploaded; health data and other sports never leave your device, and the account e-mail is stripped from file names. An export with ~15,000 files is triaged in a few seconds, and memory stays flat because the archive is read lazily.
- Only runs are imported. Other sports and non-activity files are reported as *skipped*.
- The browser gzips files before upload and sends them three at a time.
- Duplicates are detected from the file hash and the start time, so the same run as TCX and as FIT is imported once.
- GPS, heart rate, cadence, power and laps are read when present. Runs without GPS (treadmill) still work.

Activity files contain your GPS tracks. They stay in your own database and are never sent to third parties: the only outside requests are for map tiles, plus summaries without GPS and your body profile sent to the AI provider, only if the server enables the optional AI features.

## Stack

Built on the [Full Stack FastAPI Template](https://github.com/fastapi/full-stack-fastapi-template):

- **Backend**:
  - FastAPI, SQLModel, PostgreSQL and Alembic
  - analytics in NumPy as pure functions under `backend/app/analytics`, called by services in `backend/app/services`
  - TCX parsing with `defusedxml`; FIT parsing with Garmin's `garmin-fit-sdk`
  - the optional AI features on the `openai` SDK against any OpenAI-compatible API (`backend/app/ai`): the coach (`backend/app/coach`, a streaming agentic loop with tenant-scoped tools) and training plans (`backend/app/plans`, rule-based guardrails, prompts and background jobs)
  - JWT auth
- **Frontend**:
  - React, TypeScript, Vite, TanStack Router/Query, Tailwind and shadcn/ui
  - a generated OpenAPI client
  - ECharts for the charts (modular import, one instance per multi-lane view, connected groups for synced tooltips)
  - Leaflet for the map
  - zip.js to read Garmin exports in the browser, and a small FIT header reader to keep only runs
- **Tests**: Pytest for analytics, FIT parsing, the API, the coach loop and plan generation (with a scripted fake model, plus the real SDK over a mocked transport), the plan guardrails and tenant isolation. Playwright end-to-end tests cover upload, the Garmin export import, telemetry, sign-up rules, and the coach and plan UIs (with mocked streams).
- **Ops**: Docker Compose (Traefik, Postgres, Mailpit); GitHub Actions for tests, end-to-end tests and an opt-in deploy.

### Multi-tenancy

- Each user belongs to a `Tenant`. A new user gets a personal tenant unless the admin adds them to an existing one.
- Every domain table stores `tenant_id` and `user_id`: activities, streams, laps, goals, athlete profile, coach conversations and training plans.
- API handlers receive a `TenantScope` and build every query through it. A row outside the scope returns **404**, not 403, so IDs from other tenants are not disclosed.
- Deleting a user cascades to their data and removes the tenant once it is empty.

## Getting started

Create your local `.env` (git-ignored) with generated secrets, then start the stack:

```bash
python3 scripts/generate_env.py
docker compose watch
```

The script lists every setting the stack uses (the template is `.env.example`, which CI uses as is), generates `SECRET_KEY`, `POSTGRES_PASSWORD` and `FIRST_SUPERUSER_PASSWORD`, and keeps any value you already set. It never prints the secrets: your admin password is `FIRST_SUPERUSER_PASSWORD` in `.env`. If a database already exists from an earlier start, add `--sync-docker` while the stack runs: it applies the passwords in `.env` to the database and the admin account, then recreates the containers.

The first start builds the images; then a one-shot `prestart` service applies the database migrations and creates the first superuser before the backend starts. It runs on every start and does nothing when the database is already up to date.

- App: http://localhost:8000. Log in with `FIRST_SUPERUSER` / `FIRST_SUPERUSER_PASSWORD` from `.env`.
- API docs: http://localhost:8000/docs
- Mailpit: http://localhost:8025

For local development without Docker (FastAPI and the Vite dev server), see [development.md](./development.md).

### Accounts

Self sign-up is **closed**: the sign-up page redirects to the login page and `POST /users/signup` answers 403. The admin (the first superuser) creates accounts on the **Admin** page and hands out the passwords; users can change them under Settings. To reopen sign-up, set `USERS_OPEN_REGISTRATION=true`.

### AI features (coach and training plans)

Set these in `.env` (Docker Compose) or as environment variables / secrets of the deployment, then restart the backend:

```bash
AI_API_KEY=...                      # enables the coach and plans; leave empty to keep them off
AI_BASE_URL=https://api.mistral.ai/v1   # optional: any OpenAI-compatible endpoint
AI_MODEL=mistral-large-4-0          # optional
AI_REASONING_EFFORT=high            # optional: used for plans; "none" turns it off
COACH_DAILY_MESSAGES=40             # optional: per-user coach messages per 24 h
PLAN_DAILY_GENERATIONS=10           # optional: per-user plans and reviews per 24 h
```

The server keeps the key: it never reaches the browser.

**Default model: Mistral Large 4** (`mistral-large-4-0`), Mistral's most capable model. It costs $0.70 per million input tokens and $2.10 per million output tokens ([pricing](https://docs.mistral.ai/inference/pricing)), has a 1M context, and supports tool calls, JSON-schema output and adjustable reasoning, which is everything the app uses. Mistral is an EU company, which suits health data. As a rough guide, one plan (about 10K tokens in, 10-20K out with reasoning) costs about 5 cents, a weekly review 2-3 cents, and a coach message 1-3 cents. For about a quarter of the cost, `mistral-small-2603` (Mistral Small 4) also works.

To set it up:

1. Create a key in the [Mistral console](https://console.mistral.ai/). The API needs a pay-as-you-go plan; set a monthly spending limit there.
2. In the console's privacy settings, turn off **Anonymous improvement data** so your requests are not used for training.

Other providers work by changing three variables, for example:

| Provider | `AI_BASE_URL` | `AI_MODEL` |
|---|---|---|
| OpenAI | `https://api.openai.com/v1` | e.g. `gpt-4o-mini` |
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/` | e.g. `gemini-2.5-flash-lite` |
| DeepSeek | `https://api.deepseek.com` | e.g. `deepseek-chat` |
| OpenRouter | `https://openrouter.ai/api/v1` | any listed model |

Check each provider's data policy before sending training and body data: some free tiers train on requests, and some providers store data outside the EU.

### Map tiles

By default the map uses the public OpenStreetMap tile server, with a CSS filter for dark mode. That server is fine for development and light personal use, but its [tile usage policy](https://operations.osmfoundation.org/policies/tiles/) does not allow heavy traffic. For a public deployment, use a tile provider and set:

```bash
VITE_MAP_TILES_LIGHT=https://{s}.example.com/light/{z}/{x}/{y}.png?key=...
VITE_MAP_TILES_DARK=https://{s}.example.com/dark/{z}/{x}/{y}.png?key=...   # optional
```

These are build-time variables for the frontend. Add attribution as required by your provider.

## Tests

```bash
# backend (needs a PostgreSQL database)
cd backend && bash scripts/test.sh

# end-to-end (needs the stack running)
cd frontend && bunx playwright test
```

## Deployment

- **FastAPI Cloud**: see [deployment.md](./deployment.md). The `Deploy` workflow only runs when the repository variable `DEPLOY_ENABLED` is `true`, so pushing to `main` does nothing until the cloud app and its secrets are configured.
- **Self-hosted with Docker Compose and Traefik**: see [deployment-docker-compose.md](./deployment-docker-compose.md). It includes a one-script deploy to a Google Cloud VM (works on the free `e2-micro`).

Before any deployment, change `SECRET_KEY`, `POSTGRES_PASSWORD` and `FIRST_SUPERUSER_PASSWORD`. To enable the AI coach and training plans, add `AI_API_KEY` as a secret of the deployment (see [AI features](#ai-features-coach-and-training-plans)).

## License

MIT. Based on the Full Stack FastAPI Template by Sebastián Ramírez, also MIT. See [LICENSE](./LICENSE).
