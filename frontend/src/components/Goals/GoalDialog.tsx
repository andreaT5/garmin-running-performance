import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation } from "@tanstack/react-query"
import { Plus } from "lucide-react"
import { useState } from "react"
import { useForm } from "react-hook-form"
import { z } from "zod"

import { type GoalCreate, GoalsService } from "@/client"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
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
import useCustomToast from "@/hooks/useCustomToast"
import { isoDate, parseDuration } from "@/lib/format"
import { handleError } from "@/utils"
import {
  GOAL_TYPE_LABELS,
  GOAL_TYPES,
  type GoalType,
  PERIOD_LABELS,
  PERIODS,
  RACE_OPTIONS,
  targetUnit,
} from "./goalFormat"

const schema = z
  .object({
    title: z.string().min(1, "Title is required").max(255),
    goal_type: z.enum(GOAL_TYPES),
    period: z.enum(PERIODS),
    target: z.string().min(1, "Target is required"),
    race_distance_m: z.string(),
    start_date: z.string(),
    end_date: z.string(),
  })
  .superRefine((d, ctx) => {
    if (toTarget(d.goal_type, d.target) == null)
      ctx.addIssue({
        code: "custom",
        path: ["target"],
        message: `Enter a valid value in ${targetUnit(d.goal_type)}`,
      })
    if (d.period === "custom" && (!d.start_date || !d.end_date))
      ctx.addIssue({
        code: "custom",
        path: ["end_date"],
        message: "Pick start and end dates",
      })
    if (d.start_date && d.end_date && d.end_date < d.start_date)
      ctx.addIssue({
        code: "custom",
        path: ["end_date"],
        message: "End must be after start",
      })
  })
type FormData = z.infer<typeof schema>

function toTarget(type: GoalType, text: string): number | null {
  const t = text.trim().replace(",", ".")
  if (type === "race_time") return parseDuration(t)
  if (type === "duration") {
    if (t.includes(":")) return parseDuration(`${t}:00`)
    const h = Number(t)
    return Number.isFinite(h) && h > 0 ? h * 3600 : null
  }
  const n = Number(t)
  if (!Number.isFinite(n) || n <= 0) return null
  return type === "distance" ? n * 1000 : n
}

export function GoalDialog({ onSaved }: { onSaved: () => void }) {
  const [open, setOpen] = useState(false)
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const form = useForm<FormData>({
    resolver: zodResolver(schema),
    defaultValues: {
      title: "",
      goal_type: "distance",
      period: "week",
      target: "",
      race_distance_m: "10000",
      start_date: "",
      end_date: "",
    },
  })
  const type = form.watch("goal_type")
  const period = form.watch("period")

  const mutation = useMutation({
    mutationFn: (body: GoalCreate) => GoalsService.createGoal({ body }),
    onSuccess: () => {
      showSuccessToast("Goal created")
      form.reset()
      setOpen(false)
    },
    onError: handleError.bind(showErrorToast),
    onSettled: onSaved,
  })

  const onSubmit = (d: FormData) =>
    mutation.mutate({
      title: d.title,
      goal_type: d.goal_type,
      period:
        d.goal_type === "race_time" && d.period !== "custom"
          ? "custom"
          : d.period,
      target_value: toTarget(d.goal_type, d.target) as number,
      race_distance_m:
        d.goal_type === "race_time" ? Number(d.race_distance_m) : null,
      start_date: d.start_date || null,
      end_date: d.end_date || null,
    })

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus className="size-4" /> New goal
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New goal</DialogTitle>
          <DialogDescription>
            Volume goals track progress over a period; race-time goals track
            your predicted time from recent efforts.
          </DialogDescription>
        </DialogHeader>
        <Form {...form}>
          <form onSubmit={form.handleSubmit(onSubmit)} className="grid gap-4">
            <FormField
              control={form.control}
              name="title"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Title</FormLabel>
                  <FormControl>
                    <Input placeholder="e.g. 40 km per week" {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            <div className="grid grid-cols-2 gap-4">
              <FormField
                control={form.control}
                name="goal_type"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Type</FormLabel>
                    <Select
                      value={field.value}
                      onValueChange={(v) => {
                        field.onChange(v)
                        if (v === "race_time") {
                          form.setValue("period", "custom")
                          if (!form.getValues("start_date"))
                            form.setValue("start_date", isoDate(new Date()))
                        }
                      }}
                    >
                      <FormControl>
                        <SelectTrigger className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                      </FormControl>
                      <SelectContent>
                        {GOAL_TYPES.map((t) => (
                          <SelectItem key={t} value={t}>
                            {GOAL_TYPE_LABELS[t]}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </FormItem>
                )}
              />
              {type === "race_time" ? (
                <FormField
                  control={form.control}
                  name="race_distance_m"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Race</FormLabel>
                      <Select
                        value={field.value}
                        onValueChange={field.onChange}
                      >
                        <FormControl>
                          <SelectTrigger className="w-full">
                            <SelectValue />
                          </SelectTrigger>
                        </FormControl>
                        <SelectContent>
                          {RACE_OPTIONS.map((r) => (
                            <SelectItem key={r.value} value={String(r.value)}>
                              {r.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </FormItem>
                  )}
                />
              ) : (
                <FormField
                  control={form.control}
                  name="period"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Period</FormLabel>
                      <Select
                        value={field.value}
                        onValueChange={field.onChange}
                      >
                        <FormControl>
                          <SelectTrigger className="w-full">
                            <SelectValue />
                          </SelectTrigger>
                        </FormControl>
                        <SelectContent>
                          {PERIODS.map((p) => (
                            <SelectItem key={p} value={p}>
                              {PERIOD_LABELS[p]}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </FormItem>
                  )}
                />
              )}
            </div>
            <FormField
              control={form.control}
              name="target"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>
                    {type === "race_time" ? "Target time" : "Target"} (
                    {targetUnit(type)})
                  </FormLabel>
                  <FormControl>
                    <Input
                      inputMode={type === "race_time" ? "text" : "decimal"}
                      placeholder={
                        type === "race_time"
                          ? "49:30"
                          : type === "duration"
                            ? "5 or 5:30"
                            : "40"
                      }
                      {...field}
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            {(period === "custom" || type === "race_time") && (
              <div className="grid grid-cols-2 gap-4">
                <FormField
                  control={form.control}
                  name="start_date"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>Start</FormLabel>
                      <FormControl>
                        <Input type="date" {...field} />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
                <FormField
                  control={form.control}
                  name="end_date"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>
                        {type === "race_time" ? "Race day" : "End"}
                      </FormLabel>
                      <FormControl>
                        <Input type="date" {...field} />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
                {type === "race_time" && (
                  <FormDescription className="col-span-2">
                    The prediction uses your best effort of the last 90 days
                    (VDOT).
                  </FormDescription>
                )}
              </div>
            )}
            <DialogFooter>
              <DialogClose asChild>
                <Button
                  variant="outline"
                  type="button"
                  disabled={mutation.isPending}
                >
                  Cancel
                </Button>
              </DialogClose>
              <LoadingButton type="submit" loading={mutation.isPending}>
                Create
              </LoadingButton>
            </DialogFooter>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  )
}
