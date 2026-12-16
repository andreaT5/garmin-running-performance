import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation, useQuery } from "@tanstack/react-query"
import { useForm } from "react-hook-form"
import { z } from "zod"

import {
  type AthleteProfilePublic,
  type AthleteProfileUpdate,
  AthleteService,
  type ThresholdValue,
  type ZoneBand,
} from "@/client"
import { useChartPalette } from "@/components/charts/palette"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Form,
  FormControl,
  FormDescription,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from "@/components/ui/form"
import { Input } from "@/components/ui/input"
import { LoadingButton } from "@/components/ui/loading-button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { profileQuery, useInvalidateAll } from "@/hooks/queries"
import useCustomToast from "@/hooks/useCustomToast"
import {
  fmtNum,
  fmtPace,
  fmtPaceSec,
  paceBand,
  parsePace,
  zoneRange,
} from "@/lib/format"
import { handleError } from "@/utils"

const optionalInt = (min: number, max: number) =>
  z
    .string()
    .refine(
      (v) =>
        !v ||
        (Number.isInteger(Number(v)) && Number(v) >= min && Number(v) <= max),
      {
        message: `Between ${min} and ${max}`,
      },
    )
const optionalNum = (min: number, max: number) =>
  z
    .string()
    .refine(
      (v) =>
        !v ||
        (Number(v.replace(",", ".")) >= min &&
          Number(v.replace(",", ".")) <= max),
      {
        message: `Between ${min} and ${max}`,
      },
    )

const schema = z
  .object({
    sex: z.enum(["unset", "male", "female"]),
    birth_year: optionalInt(1920, new Date().getFullYear() - 5),
    weight_kg: optionalNum(25, 250),
    height_cm: optionalNum(100, 250),
    max_hr: optionalInt(120, 230),
    resting_hr: optionalInt(30, 110),
    lthr: optionalInt(100, 220),
    threshold_pace: z.string().refine((v) => {
      if (!v) return true
      const s = parsePace(v)
      return s != null && s >= 150 && s <= 600
    }, "Use m:ss per km, e.g. 4:30"),
    critical_power_w: optionalInt(50, 800),
    hr_zone_method: z.enum(["max_hr", "hrr", "lthr"]),
  })
  .superRefine((d, ctx) => {
    if (d.max_hr && d.resting_hr && Number(d.resting_hr) >= Number(d.max_hr))
      ctx.addIssue({
        code: "custom",
        path: ["resting_hr"],
        message: "Must be below max HR",
      })
    if (d.max_hr && d.lthr && Number(d.lthr) > Number(d.max_hr))
      ctx.addIssue({
        code: "custom",
        path: ["lthr"],
        message: "Cannot exceed max HR",
      })
  })
type FormData = z.infer<typeof schema>

const str = (v?: number | null) => (v == null ? "" : String(v))
const num = (v: string) => (v ? Number(v.replace(",", ".")) : null)

function toForm(p: AthleteProfilePublic): FormData {
  return {
    sex: (p.sex as "male" | "female") ?? "unset",
    birth_year: str(p.birth_year),
    weight_kg: str(p.weight_kg),
    height_cm: str(p.height_cm),
    max_hr: str(p.max_hr),
    resting_hr: str(p.resting_hr),
    lthr: str(p.lthr),
    threshold_pace: p.threshold_speed_mps
      ? fmtPaceSec(1000 / p.threshold_speed_mps)
      : "",
    critical_power_w: str(p.critical_power_w),
    hr_zone_method:
      (p.hr_zone_method as FormData["hr_zone_method"]) ?? "max_hr",
  }
}

export default function AthleteProfile() {
  const { data, isLoading } = useQuery(profileQuery())
  if (isLoading || !data) return <Skeleton className="h-96 max-w-3xl" />
  return <ProfileForm profile={data} />
}

function ProfileForm({ profile }: { profile: AthleteProfilePublic }) {
  const invalidate = useInvalidateAll()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const form = useForm<FormData>({
    resolver: zodResolver(schema),
    values: toForm(profile),
  })
  const mutation = useMutation({
    mutationFn: (body: AthleteProfileUpdate) =>
      AthleteService.updateProfile({ body }),
    onSuccess: () =>
      showSuccessToast("Profile saved — all activities were recalculated"),
    onError: handleError.bind(showErrorToast),
    onSettled: () => invalidate(),
  })

  const onSubmit = (d: FormData) => {
    const pace = parsePace(d.threshold_pace)
    mutation.mutate({
      sex: d.sex === "unset" ? null : d.sex,
      birth_year: num(d.birth_year),
      weight_kg: num(d.weight_kg),
      height_cm: num(d.height_cm),
      max_hr: num(d.max_hr),
      resting_hr: num(d.resting_hr),
      lthr: num(d.lthr),
      threshold_speed_mps: pace ? 1000 / pace : null,
      critical_power_w: num(d.critical_power_w),
      hr_zone_method: d.hr_zone_method,
    })
  }

  const e = profile.effective
  const field = (
    name: keyof FormData,
    label: string,
    opts: {
      placeholder?: string
      unit?: string
      eff?: ThresholdValue | null
      fmt?: (v: number) => string
    } = {},
  ) => (
    <FormField
      control={form.control}
      name={name}
      render={({ field: f }) => (
        <FormItem>
          <FormLabel>
            {label}
            {opts.unit && (
              <span className="text-muted-foreground font-normal">
                ({opts.unit})
              </span>
            )}
          </FormLabel>
          <FormControl>
            <Input
              inputMode="decimal"
              placeholder={opts.placeholder ?? "auto"}
              {...f}
            />
          </FormControl>
          {opts.eff && (
            <FormDescription className="text-xs">
              In use:{" "}
              {opts.fmt ? opts.fmt(opts.eff.value) : fmtNum(opts.eff.value)}{" "}
              <SourceTag source={opts.eff.source} />
            </FormDescription>
          )}
          <FormMessage />
        </FormItem>
      )}
    />
  )

  return (
    <div className="grid max-w-5xl gap-6 lg:grid-cols-5">
      <Card className="lg:col-span-3">
        <CardHeader>
          <CardTitle>Athlete profile</CardTitle>
          <CardDescription>
            Leave a field empty to let the app estimate it from your runs.
            Saving recalculates zones, training load and insights for every
            activity.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Form {...form}>
            <form onSubmit={form.handleSubmit(onSubmit)} className="grid gap-5">
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                <FormField
                  control={form.control}
                  name="sex"
                  render={({ field: f }) => (
                    <FormItem>
                      <FormLabel>Sex</FormLabel>
                      <Select value={f.value} onValueChange={f.onChange}>
                        <FormControl>
                          <SelectTrigger className="w-full">
                            <SelectValue />
                          </SelectTrigger>
                        </FormControl>
                        <SelectContent>
                          <SelectItem value="unset">Not set</SelectItem>
                          <SelectItem value="male">Male</SelectItem>
                          <SelectItem value="female">Female</SelectItem>
                        </SelectContent>
                      </Select>
                      <FormDescription className="text-xs">
                        Used for TRIMP
                      </FormDescription>
                    </FormItem>
                  )}
                />
                {field("birth_year", "Birth year", { placeholder: "1990" })}
                {field("weight_kg", "Weight", {
                  unit: "kg",
                  placeholder: "70",
                })}
                {field("height_cm", "Height", {
                  unit: "cm",
                  placeholder: "178",
                })}
              </div>
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                {field("max_hr", "Max HR", { unit: "bpm", eff: e.max_hr })}
                {field("resting_hr", "Resting HR", {
                  unit: "bpm",
                  eff: e.resting_hr,
                })}
                {field("lthr", "Threshold HR", { unit: "bpm", eff: e.lthr })}
                {field("threshold_pace", "Threshold pace", {
                  unit: "/km",
                  placeholder: "4:30",
                  eff: e.threshold_speed_mps,
                  fmt: (v) => fmtPace(v),
                })}
                {field("critical_power_w", "Critical power", {
                  unit: "W",
                  eff: e.critical_power_w,
                })}
                <FormField
                  control={form.control}
                  name="hr_zone_method"
                  render={({ field: f }) => (
                    <FormItem>
                      <FormLabel>HR zones based on</FormLabel>
                      <Select value={f.value} onValueChange={f.onChange}>
                        <FormControl>
                          <SelectTrigger className="w-full">
                            <SelectValue />
                          </SelectTrigger>
                        </FormControl>
                        <SelectContent>
                          <SelectItem value="max_hr">% of max HR</SelectItem>
                          <SelectItem value="hrr">
                            Heart-rate reserve
                          </SelectItem>
                          <SelectItem value="lthr">
                            % of threshold HR
                          </SelectItem>
                        </SelectContent>
                      </Select>
                    </FormItem>
                  )}
                />
              </div>
              <div>
                <LoadingButton type="submit" loading={mutation.isPending}>
                  Save & recalculate
                </LoadingButton>
              </div>
            </form>
          </Form>
        </CardContent>
      </Card>
      <div className="flex flex-col gap-4 lg:col-span-2">
        <ZonesCard
          title="Heart-rate zones"
          bands={profile.hr_zones}
          fmt={(b) => zoneRange(b.low, b.high, (v) => fmtNum(v), "bpm")}
        />
        <ZonesCard
          title="Pace zones"
          bands={profile.pace_zones}
          fmt={(b) => paceBand(b.low, b.high)}
        />
        {profile.power_zones.length > 0 && (
          <ZonesCard
            title="Power zones"
            bands={profile.power_zones}
            fmt={(b) => zoneRange(b.low, b.high, (v) => fmtNum(v), "W")}
          />
        )}
        {e.vdot != null && (
          <p className="text-xs text-muted-foreground">
            Current VDOT {fmtNum(e.vdot, 1)} (from your best recent effort).
          </p>
        )}
      </div>
    </div>
  )
}

function SourceTag({ source }: { source: ThresholdValue["source"] }) {
  const label = {
    profile: "profile",
    estimated: "estimated",
    default: "default",
  }[source]
  return (
    <span className="rounded border px-1 py-px text-[10px] uppercase tracking-wide">
      {label}
    </span>
  )
}

function ZonesCard({
  title,
  bands,
  fmt,
}: {
  title: string
  bands: ZoneBand[]
  fmt: (b: ZoneBand) => string
}) {
  const p = useChartPalette()
  return (
    <Card className="gap-2 py-4">
      <CardHeader className="px-4">
        <CardTitle className="text-sm">{title}</CardTitle>
      </CardHeader>
      <CardContent className="px-4">
        <ul className="flex flex-col gap-1.5 text-sm">
          {bands.map((b, i) => (
            <li key={b.zone} className="flex items-center gap-2">
              <span
                aria-hidden
                className="h-4 w-1.5 rounded-full"
                style={{ background: p.zones[i] }}
              />
              <span className="w-6 font-medium">Z{b.zone}</span>
              <span className="text-muted-foreground">{b.name}</span>
              <span className="ml-auto tabular-nums">{fmt(b)}</span>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}
