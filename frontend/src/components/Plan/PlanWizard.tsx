import { useQuery } from "@tanstack/react-query"
import {
  CalendarRange,
  Flag,
  Gauge,
  Scale,
  Sparkles,
  TriangleAlert,
} from "lucide-react"
import { type FormEvent, useEffect, useMemo, useState } from "react"

import {
  type AthleteProfilePublic,
  type AthleteProfileUpdate,
  AthleteService,
  type PlanCreate,
} from "@/client"
import { AmbitionPicker } from "@/components/Plan/AmbitionPicker"
import { DayPicker } from "@/components/Plan/DayPicker"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import { goalsQuery, profileQuery, recordsQuery } from "@/hooks/queries"
import { fmtDate, fmtDuration, parseDuration } from "@/lib/format"
import { type Ambition, DAYS } from "@/lib/plans"

const DISTANCES = [
  { value: "5000", label: "5 km" },
  { value: "10000", label: "10 km" },
  { value: "21097.5", label: "Half marathon" },
  { value: "42195", label: "Marathon" },
  { value: "custom", label: "Other distance" },
]

const NEW = "new"

function isoDay(offsetDays: number): string {
  const d = new Date()
  d.setDate(d.getDate() + offsetDays)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`
}

const str = (v?: number | null) => (v == null ? "" : String(v))

/** The full profile with new body metrics (the profile endpoint is a PUT). */
function withBody(
  p: AthleteProfilePublic | undefined,
  body: Pick<
    AthleteProfileUpdate,
    "weight_kg" | "height_cm" | "birth_year" | "sex"
  >,
): AthleteProfileUpdate {
  return {
    sex: (p?.sex as AthleteProfileUpdate["sex"]) ?? null,
    birth_year: p?.birth_year ?? null,
    max_hr: p?.max_hr ?? null,
    resting_hr: p?.resting_hr ?? null,
    lthr: p?.lthr ?? null,
    threshold_speed_mps: p?.threshold_speed_mps ?? null,
    critical_power_w: p?.critical_power_w ?? null,
    hr_zone_method:
      (p?.hr_zone_method as AthleteProfileUpdate["hr_zone_method"]) ?? null,
    ...body,
  }
}

export function PlanWizard({
  busy,
  onSubmit,
}: {
  busy: boolean
  onSubmit: (body: PlanCreate) => Promise<void>
}) {
  const { data: goals } = useQuery(goalsQuery())
  const { data: profile } = useQuery(profileQuery())
  const { data: records } = useQuery(recordsQuery())

  const today = isoDay(0)
  const raceGoals = useMemo(
    () =>
      (goals?.data ?? []).filter(
        (g) =>
          g.is_active &&
          g.goal_type === "race_time" &&
          g.race_distance_m &&
          g.end_date &&
          g.end_date > isoDay(7),
      ),
    [goals],
  )

  const [goalId, setGoalId] = useState(NEW)
  const [name, setName] = useState("")
  const [distance, setDistance] = useState("21097.5")
  const [customKm, setCustomKm] = useState("")
  const [raceDate, setRaceDate] = useState(isoDay(84))
  const [target, setTarget] = useState("")
  const [targetTouched, setTargetTouched] = useState(false)
  const [runDays, setRunDays] = useState<number[]>([1, 3, 6])
  const [longDay, setLongDay] = useState<number | null>(6)
  const [notes, setNotes] = useState("")
  const [ambition, setAmbition] = useState<Ambition>("balanced")
  const [weight, setWeight] = useState("")
  const [height, setHeight] = useState("")
  const [birthYear, setBirthYear] = useState("")
  const [sex, setSex] = useState<string>("")
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!profile) return
    setWeight((v) => v || str(profile.weight_kg))
    setHeight((v) => v || str(profile.height_cm))
    setBirthYear((v) => v || str(profile.birth_year))
    setSex((v) => v || (profile.sex ?? ""))
  }, [profile])

  const distanceM =
    distance === "custom" ? Number(customKm) * 1000 : Number(distance)
  const prediction = records?.predictions.find(
    (p) => Math.abs(p.distance_m - distanceM) < 1,
  )?.vdot_time_s
  // Prefill the target with the current prediction until the user edits it
  useEffect(() => {
    if (!targetTouched)
      setTarget(prediction ? fmtDuration(Math.round(prediction)) : "")
  }, [prediction, targetTouched])

  useEffect(() => {
    if (longDay !== null && !runDays.includes(longDay))
      setLongDay(runDays.length ? runDays[runDays.length - 1] : null)
  }, [runDays, longDay])

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError(null)
    const w = Number(weight)
    const h = Number(height)
    if (!(w >= 25 && w <= 250) || !(h >= 100 && h <= 250)) {
      setError(
        "Enter your weight (kg) and height (cm): the plan adapts to them",
      )
      return
    }
    if (runDays.length < 2) {
      setError("Choose at least two running days")
      return
    }
    const body: PlanCreate = {
      run_days: runDays,
      long_run_day: longDay,
      ambition,
      notes: notes.trim() || null,
      language: navigator.language || "en",
    }
    if (goalId === NEW) {
      const seconds = parseDuration(target)
      if (!(distanceM >= 1000 && distanceM <= 100000)) {
        setError("The race distance must be between 1 and 100 km")
        return
      }
      if (!seconds) {
        setError("Enter a target time such as 1:55:00")
        return
      }
      body.race = {
        name:
          name.trim() ||
          DISTANCES.find((d) => d.value === distance)?.label ||
          "Race",
        distance_m: distanceM,
        date: raceDate,
        target_time_s: seconds,
      }
    } else {
      body.goal_id = goalId
    }
    const year = birthYear ? Number(birthYear) : null
    const changed =
      w !== profile?.weight_kg ||
      h !== profile?.height_cm ||
      year !== (profile?.birth_year ?? null) ||
      (sex || null) !== (profile?.sex ?? null)
    try {
      setSaving(true)
      if (changed)
        await AthleteService.updateProfile({
          body: withBody(profile, {
            weight_kg: w,
            height_cm: h,
            birth_year: year,
            sex: (sex || null) as AthleteProfileUpdate["sex"],
          }),
        })
    } catch {
      setError("Could not save your profile. Check the values and retry.")
      return
    } finally {
      setSaving(false)
    }
    await onSubmit(body)
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Sparkles className="size-5 text-primary" /> Build your plan
        </CardTitle>
        <CardDescription>
          The AI designs a week-by-week calendar from your race, the days you
          can run, your recent training and your body. Safety rules check every
          week before it reaches you.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="flex flex-col gap-6" onSubmit={submit}>
          <section className="flex flex-col gap-3" aria-labelledby="race-h">
            <h3 id="race-h" className="flex items-center gap-2 font-semibold">
              <Flag className="size-4 text-muted-foreground" /> The race
            </h3>
            {raceGoals.length > 0 && (
              <div className="grid gap-1.5">
                <Label htmlFor="plan-goal">Goal</Label>
                <Select value={goalId} onValueChange={setGoalId}>
                  <SelectTrigger id="plan-goal" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {raceGoals.map((g) => (
                      <SelectItem key={g.id} value={g.id}>
                        {g.title} · {fmtDate(g.end_date)} ·{" "}
                        {fmtDuration(g.target_value)}
                      </SelectItem>
                    ))}
                    <SelectItem value={NEW}>A new race…</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            )}
            {goalId === NEW && (
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="grid gap-1.5 sm:col-span-2">
                  <Label htmlFor="race-name">Race name</Label>
                  <Input
                    id="race-name"
                    placeholder="e.g. City Half Marathon"
                    value={name}
                    maxLength={200}
                    onChange={(e) => setName(e.target.value)}
                  />
                </div>
                <div className="grid gap-1.5">
                  <Label htmlFor="race-distance">Distance</Label>
                  <Select value={distance} onValueChange={setDistance}>
                    <SelectTrigger id="race-distance" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {DISTANCES.map((d) => (
                        <SelectItem key={d.value} value={d.value}>
                          {d.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                {distance === "custom" && (
                  <div className="grid gap-1.5">
                    <Label htmlFor="race-km">Distance (km)</Label>
                    <Input
                      id="race-km"
                      inputMode="decimal"
                      value={customKm}
                      onChange={(e) => setCustomKm(e.target.value)}
                    />
                  </div>
                )}
                <div className="grid gap-1.5">
                  <Label htmlFor="race-date">Race day</Label>
                  <Input
                    id="race-date"
                    type="date"
                    min={isoDay(8)}
                    max={isoDay(7 * 32)}
                    value={raceDate}
                    onChange={(e) => setRaceDate(e.target.value)}
                    required
                  />
                </div>
                <div className="grid gap-1.5">
                  <Label htmlFor="race-target">Target time</Label>
                  <Input
                    id="race-target"
                    placeholder="h:mm:ss"
                    value={target}
                    onChange={(e) => {
                      setTarget(e.target.value)
                      setTargetTouched(true)
                    }}
                  />
                  <p className="text-xs text-muted-foreground">
                    {prediction
                      ? `Your current prediction is ${fmtDuration(Math.round(prediction))}.`
                      : "Be honest: the plan is built to reach it safely."}
                  </p>
                </div>
              </div>
            )}
          </section>

          <section className="flex flex-col gap-3" aria-labelledby="days-h">
            <h3 id="days-h" className="flex items-center gap-2 font-semibold">
              <CalendarRange className="size-4 text-muted-foreground" /> When
              you can run
            </h3>
            <DayPicker value={runDays} onChange={setRunDays} />
            {runDays.length > 0 && runDays.length < 3 && distanceM > 15000 && (
              <p
                className="flex items-start gap-1.5 text-sm text-muted-foreground"
                data-testid="few-days-warning"
              >
                <TriangleAlert className="mt-0.5 size-3.5 shrink-0 text-amber-600" />
                {`With ${runDays.length === 1 ? "one day" : "two days"} a week the long run carries the whole preparation for a ${distanceM > 30000 ? "marathon" : "half marathon"}. Three days (even one short easy run) make the race much more comfortable.`}
              </p>
            )}
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="grid gap-1.5">
                <Label htmlFor="long-day">Long run on</Label>
                <Select
                  value={longDay === null ? "" : String(longDay)}
                  onValueChange={(v) => setLongDay(Number(v))}
                >
                  <SelectTrigger id="long-day" className="w-full">
                    <SelectValue placeholder="Any day" />
                  </SelectTrigger>
                  <SelectContent>
                    {runDays.map((d) => (
                      <SelectItem key={d} value={String(d)}>
                        {DAYS[d].long}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="grid gap-1.5 sm:col-span-2">
                <Label htmlFor="plan-notes">
                  Anything the coach should know
                </Label>
                <Textarea
                  id="plan-notes"
                  placeholder="Old injuries, time limits on weekdays, a treadmill only in winter…"
                  value={notes}
                  maxLength={1000}
                  onChange={(e) => setNotes(e.target.value)}
                />
              </div>
            </div>
          </section>

          <section className="flex flex-col gap-3" aria-labelledby="ambition-h">
            <h3
              id="ambition-h"
              className="flex items-center gap-2 font-semibold"
            >
              <Gauge className="size-4 text-muted-foreground" /> How hard
            </h3>
            <AmbitionPicker
              value={ambition}
              onChange={setAmbition}
              labelledBy="ambition-h"
            />
          </section>

          <section className="flex flex-col gap-3" aria-labelledby="body-h">
            <h3 id="body-h" className="flex items-center gap-2 font-semibold">
              <Scale className="size-4 text-muted-foreground" /> Your body
            </h3>
            <p className="-mt-1 text-xs text-muted-foreground">
              Weight and height set how fast the volume may grow (impact load);
              age sets how often a lighter week comes. Saved to your athlete
              profile.
            </p>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="grid gap-1.5">
                <Label htmlFor="body-weight">Weight (kg)</Label>
                <Input
                  id="body-weight"
                  inputMode="decimal"
                  value={weight}
                  onChange={(e) => setWeight(e.target.value)}
                  required
                />
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="body-height">Height (cm)</Label>
                <Input
                  id="body-height"
                  inputMode="numeric"
                  value={height}
                  onChange={(e) => setHeight(e.target.value)}
                  required
                />
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="body-year">Birth year</Label>
                <Input
                  id="body-year"
                  inputMode="numeric"
                  value={birthYear}
                  onChange={(e) => setBirthYear(e.target.value)}
                />
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="body-sex">Sex</Label>
                <Select value={sex} onValueChange={setSex}>
                  <SelectTrigger id="body-sex" className="w-full">
                    <SelectValue placeholder="—" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="female">Female</SelectItem>
                    <SelectItem value="male">Male</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
          </section>

          {error && (
            <p className="text-sm text-destructive" role="alert">
              {error}
            </p>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <LoadingButton type="submit" loading={busy || saving}>
              <Sparkles className="size-4" /> Create my plan
            </LoadingButton>
            <span className="text-xs text-muted-foreground">
              Takes about a minute. Plans start today ({fmtDate(today)}).
            </span>
          </div>
        </form>
      </CardContent>
    </Card>
  )
}
