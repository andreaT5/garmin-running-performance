# Running Performance

[![Test Docker Compose](../../actions/workflows/test-docker-compose.yml/badge.svg)](../../actions/workflows/test-docker-compose.yml)
[![Test Backend](../../actions/workflows/test-backend.yml/badge.svg)](../../actions/workflows/test-backend.yml)
[![Playwright](../../actions/workflows/playwright.yml/badge.svg)](../../actions/workflows/playwright.yml)

A training-analysis platform for runners. Upload Garmin **TCX** files and dig into every session like race-car telemetry: stacked channels on a shared axis, a synced crosshair across charts and map, drag-to-zoom sector analysis, run-vs-run overlays, long-term trends, fitness/fatigue modelling, personal records, race predictions, coaching insights and goals.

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

- Formats: `.tcx`, `.tcx.gz`, or a `.zip` of TCX files, such as a bulk export. Each file can be up to 50 MB.
- The browser gzips files before upload and sends them three at a time.
- Duplicates are detected from the file content hash.
- GPS, heart rate, cadence, power and laps are read when present. Runs without GPS (treadmill) still work.

TCX files contain your GPS tracks. They stay in your own database and are never sent to third parties. The only outside requests are for map tiles.

## Stack

Built on the [Full Stack FastAPI Template](https://github.com/fastapi/full-stack-fastapi-template):

- **Backend**:
  - FastAPI, SQLModel, PostgreSQL and Alembic
  - analytics in NumPy as pure functions under `backend/app/analytics`, called by services in `backend/app/services`
  - TCX parsing with `defusedxml`
  - JWT auth
- **Frontend**:
  - React, TypeScript, Vite, TanStack Router/Query, Tailwind and shadcn/ui
  - a generated OpenAPI client
  - ECharts for the charts (modular import, one instance per multi-lane view, connected groups for synced tooltips)
  - Leaflet for the map
- **Tests**: Pytest for analytics, the API and tenant isolation (above 90% coverage); Playwright end-to-end tests that cover upload and telemetry.
- **Ops**: Docker Compose (Traefik, Postgres, Adminer, Mailpit); GitHub Actions for tests, end-to-end tests and an opt-in deploy.

### Multi-tenancy

- Each user belongs to a `Tenant`. Signing up creates a personal tenant.
- Every domain table stores `tenant_id` and `user_id`: activities, streams, laps, goals and athlete profile.
- API handlers receive a `TenantScope` and build every query through it. A row outside the scope returns **404**, not 403, so IDs from other tenants are not disclosed.
- Deleting a user cascades to their data and removes the tenant once it is empty.

## Getting started

The committed `.env` holds development placeholders. Replace every `changethis` value, and never commit real secrets. Then run:

```bash
docker compose watch
```

- App: http://localhost:8000. Log in with `FIRST_SUPERUSER` / `FIRST_SUPERUSER_PASSWORD` from `.env`, or sign up.
- API docs: http://localhost:8000/docs
- Adminer: http://localhost:8080. Mailpit: http://localhost:8025

For local development without Docker (FastAPI and the Vite dev server), see [development.md](./development.md).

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
- **Self-hosted with Docker Compose and Traefik**: see [deployment-docker-compose.md](./deployment-docker-compose.md).

Before any deployment, change `SECRET_KEY`, `POSTGRES_PASSWORD` and `FIRST_SUPERUSER_PASSWORD`.

## License

MIT. Based on the Full Stack FastAPI Template by Sebastián Ramírez, also MIT. See [LICENSE](./LICENSE).
