import { zodResolver } from "@hookform/resolvers/zod"
import { useMutation } from "@tanstack/react-query"
import { useNavigate } from "@tanstack/react-router"
import { Download, Pencil, Trash2 } from "lucide-react"
import { useState } from "react"
import { useForm } from "react-hook-form"
import { z } from "zod"

import {
  ActivitiesService,
  type ActivityDetail,
  type ActivityUpdate,
} from "@/client"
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
import { useInvalidateAll } from "@/hooks/queries"
import useCustomToast from "@/hooks/useCustomToast"
import {
  WORKOUT_LABELS,
  WORKOUT_TYPES,
  type WorkoutTypeKey,
} from "@/lib/format"
import { handleError } from "@/utils"

const schema = z.object({
  name: z.string().min(1, "Name is required").max(255),
  workout_type: z.enum(WORKOUT_TYPES),
  rpe: z.string(),
  notes: z.string().max(5000),
})
type FormData = z.infer<typeof schema>

export function EditActivity({ activity }: { activity: ActivityDetail }) {
  const [open, setOpen] = useState(false)
  const invalidate = useInvalidateAll()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const form = useForm<FormData>({
    resolver: zodResolver(schema),
    values: {
      name: activity.name,
      workout_type: (activity.workout_type ?? "easy") as WorkoutTypeKey,
      rpe: activity.rpe != null ? String(activity.rpe) : "none",
      notes: activity.notes ?? "",
    },
  })
  const mutation = useMutation({
    mutationFn: (body: ActivityUpdate) =>
      ActivitiesService.updateActivity({ path: { id: activity.id }, body }),
    onSuccess: () => {
      showSuccessToast("Activity updated")
      setOpen(false)
    },
    onError: handleError.bind(showErrorToast),
    onSettled: () => invalidate(),
  })

  const onSubmit = (d: FormData) =>
    mutation.mutate({
      name: d.name,
      workout_type: d.workout_type,
      rpe: d.rpe === "none" ? null : Number(d.rpe),
      notes: d.notes || null,
    })

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          <Pencil className="size-3.5" /> Edit
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Edit activity</DialogTitle>
          <DialogDescription>
            The workout type was detected automatically (
            {WORKOUT_LABELS[activity.workout_type_auto ?? "easy"]}); override it
            if needed.
          </DialogDescription>
        </DialogHeader>
        <Form {...form}>
          <form onSubmit={form.handleSubmit(onSubmit)} className="grid gap-4">
            <FormField
              control={form.control}
              name="name"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Name</FormLabel>
                  <FormControl>
                    <Input {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
            <div className="grid grid-cols-2 gap-4">
              <FormField
                control={form.control}
                name="workout_type"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Workout type</FormLabel>
                    <Select value={field.value} onValueChange={field.onChange}>
                      <FormControl>
                        <SelectTrigger className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                      </FormControl>
                      <SelectContent>
                        {WORKOUT_TYPES.map((t) => (
                          <SelectItem key={t} value={t}>
                            {WORKOUT_LABELS[t]}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </FormItem>
                )}
              />
              <FormField
                control={form.control}
                name="rpe"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Effort (RPE)</FormLabel>
                    <Select value={field.value} onValueChange={field.onChange}>
                      <FormControl>
                        <SelectTrigger className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                      </FormControl>
                      <SelectContent>
                        <SelectItem value="none">Not set</SelectItem>
                        {Array.from({ length: 10 }, (_, i) => i + 1).map(
                          (v) => (
                            <SelectItem key={v} value={String(v)}>
                              {v} / 10
                            </SelectItem>
                          ),
                        )}
                      </SelectContent>
                    </Select>
                  </FormItem>
                )}
              />
            </div>
            <FormField
              control={form.control}
              name="notes"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Notes</FormLabel>
                  <FormControl>
                    <textarea
                      {...field}
                      rows={4}
                      placeholder="How did it feel? Shoes, weather, fuelling…"
                      className="border-input placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 dark:bg-input/30 w-full rounded-md border bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:ring-[3px]"
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />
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
                Save
              </LoadingButton>
            </DialogFooter>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  )
}

export function DownloadActivity({ activity }: { activity: ActivityDetail }) {
  const { showErrorToast } = useCustomToast()
  const [busy, setBusy] = useState(false)
  const download = async () => {
    setBusy(true)
    try {
      const res = await ActivitiesService.downloadActivityFile({
        path: { id: activity.id },
        responseType: "blob",
      })
      const url = URL.createObjectURL(res.data as unknown as Blob)
      const a = document.createElement("a")
      a.href = url
      // The server sets the right name and extension (.tcx or .fit)
      a.download =
        filenameFromDisposition(
          (res as { headers?: Record<string, string> }).headers?.[
            "content-disposition"
          ],
        ) ||
        activity.source_filename?.replace(/\.gz$/, "") ||
        `${activity.id}.tcx`
      a.click()
      URL.revokeObjectURL(url)
    } catch (e) {
      handleError.call(showErrorToast, e as Error)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Button variant="outline" size="sm" onClick={download} disabled={busy}>
      <Download className="size-3.5" /> Original file
    </Button>
  )
}

function filenameFromDisposition(header: string | null | undefined) {
  return header?.match(/filename="([^"]+)"/)?.[1] ?? null
}

export function DeleteActivity({ activity }: { activity: ActivityDetail }) {
  const [open, setOpen] = useState(false)
  const navigate = useNavigate()
  const invalidate = useInvalidateAll()
  const { showSuccessToast, showErrorToast } = useCustomToast()
  const mutation = useMutation({
    mutationFn: () =>
      ActivitiesService.deleteActivity({ path: { id: activity.id } }),
    onSuccess: () => {
      showSuccessToast("Activity deleted")
      setOpen(false)
      navigate({ to: "/activities" })
    },
    onError: handleError.bind(showErrorToast),
    onSettled: () => invalidate(),
  })
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" aria-label="Delete activity">
          <Trash2 className="size-3.5" />
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Delete activity</DialogTitle>
          <DialogDescription>
            “{activity.name}” and its telemetry will be permanently deleted.
            Records, trends and fitness will be recalculated.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="outline" disabled={mutation.isPending}>
              Cancel
            </Button>
          </DialogClose>
          <LoadingButton
            variant="destructive"
            loading={mutation.isPending}
            onClick={() => mutation.mutate()}
          >
            Delete
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
