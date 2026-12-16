import { Link } from "@tanstack/react-router"
import {
  AlertOctagon,
  CheckCircle2,
  CircleDashed,
  Copy,
  FileUp,
  Loader2,
  Upload,
} from "lucide-react"
import { useCallback, useRef, useState } from "react"

import { ActivitiesService, type UploadResult } from "@/client"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { useInvalidateAll } from "@/hooks/queries"
import { cn } from "@/lib/utils"

type Status = "queued" | "uploading" | "done" | "failed"

interface Job {
  id: number
  file: File
  status: Status
  results: UploadResult[]
  error?: string
}

const ACCEPT = [".tcx", ".gz", ".zip"]
const CONCURRENCY = 3

function accepted(file: File) {
  const n = file.name.toLowerCase()
  return n.endsWith(".tcx") || n.endsWith(".tcx.gz") || n.endsWith(".zip")
}

/** Gzip plain TCX files in the browser (3–10× smaller uploads). */
async function maybeCompress(file: File): Promise<File> {
  if (
    !file.name.toLowerCase().endsWith(".tcx") ||
    typeof CompressionStream === "undefined"
  )
    return file
  try {
    const stream = file.stream().pipeThrough(new CompressionStream("gzip"))
    const blob = await new Response(stream).blob()
    return new File([blob], `${file.name}.gz`, { type: "application/gzip" })
  } catch {
    return file
  }
}

function errorMessage(e: unknown): string {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail
  if (typeof detail === "string") return detail
  if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg)
  return (e as Error)?.message ?? "Upload failed"
}

export function UploadDialog({ trigger }: { trigger?: React.ReactNode }) {
  const [open, setOpen] = useState(false)
  const [jobs, setJobs] = useState<Job[]>([])
  const [dragging, setDragging] = useState(false)
  const [phase, setPhase] = useState<"idle" | "uploading" | "recalculating">(
    "idle",
  )
  const [recomputeError, setRecomputeError] = useState(false)
  const running = phase !== "idle"
  const inputRef = useRef<HTMLInputElement>(null)
  const nextId = useRef(0)
  // Files dropped while a batch is running start another batch: only the
  // last one to finish recalculates and refreshes.
  const activeBatches = useRef(0)
  const thresholdsStale = useRef(false)
  const invalidate = useInvalidateAll()

  const update = useCallback(
    (id: number, patch: Partial<Job>) =>
      setJobs((js) => js.map((j) => (j.id === id ? { ...j, ...patch } : j))),
    [],
  )

  const run = useCallback(
    async (queue: Job[]) => {
      activeBatches.current++
      setPhase("uploading")
      let cursor = 0
      const worker = async () => {
        while (cursor < queue.length) {
          const job = queue[cursor++]
          update(job.id, { status: "uploading" })
          try {
            const file = await maybeCompress(job.file)
            const res = await ActivitiesService.uploadActivities({
              body: { files: [file] },
            })
            if (res.data.thresholds_changed) thresholdsStale.current = true
            update(job.id, { status: "done", results: res.data.results })
          } catch (e) {
            update(job.id, { status: "failed", error: errorMessage(e) })
          }
        }
      }
      await Promise.all(
        Array.from({ length: Math.min(CONCURRENCY, queue.length) }, worker),
      )
      if (--activeBatches.current > 0) return
      if (thresholdsStale.current) {
        // New runs moved the estimated thresholds: re-derive zones, load and
        // workout types of the whole history once, not after every file
        thresholdsStale.current = false
        setPhase("recalculating")
        try {
          await ActivitiesService.recomputeActivities()
        } catch {
          setRecomputeError(true)
        }
      }
      setPhase("idle")
      await invalidate()
    },
    [invalidate, update],
  )

  const addFiles = (list: FileList | File[]) => {
    const files = Array.from(list).filter(accepted)
    if (!files.length) return
    const newJobs = files.map<Job>((file) => ({
      id: nextId.current++,
      file,
      status: "queued",
      results: [],
    }))
    setJobs((js) => [...newJobs, ...js])
    void run(newJobs)
  }

  const all = jobs.flatMap((j) => j.results)
  const created = all.filter((r) => r.status === "created").length
  const dupes = all.filter((r) => r.status === "duplicate").length
  const errors =
    all.filter((r) => r.status === "error").length +
    jobs.filter((j) => j.status === "failed").length
  const done = jobs.filter(
    (j) => j.status === "done" || j.status === "failed",
  ).length

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o && running) return
        setOpen(o)
        if (!o) {
          setJobs([])
          setRecomputeError(false)
        }
      }}
    >
      <DialogTrigger asChild>
        {trigger ?? (
          <Button>
            <Upload className="size-4" /> Upload TCX
          </Button>
        )}
      </DialogTrigger>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Upload activities</DialogTitle>
          <DialogDescription>
            Garmin TCX files (also <code>.tcx.gz</code> or a <code>.zip</code>{" "}
            export). Duplicates are detected automatically.
          </DialogDescription>
        </DialogHeader>

        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragging(false)
            addFiles(e.dataTransfer.files)
          }}
          className={cn(
            "flex flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed px-6 py-10 text-center transition-colors",
            dragging ? "border-primary bg-accent" : "hover:bg-accent/40",
          )}
        >
          <FileUp className="size-8 text-muted-foreground" />
          <span className="text-sm font-medium">
            Drop files here or click to browse
          </span>
          <span className="text-xs text-muted-foreground">
            Up to 50 MB per file · multiple files supported
          </span>
        </button>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPT.join(",")}
          className="hidden"
          data-testid="upload-input"
          onChange={(e) => {
            if (e.target.files) addFiles(e.target.files)
            e.target.value = ""
          }}
        />

        {jobs.length > 0 && (
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>
                {done}/{jobs.length} files processed
              </span>
              <span className="tabular-nums">
                {created} new · {dupes} duplicates · {errors} errors
              </span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-muted">
              <div
                className="h-full bg-primary transition-all"
                style={{ width: `${(done / jobs.length) * 100}%` }}
              />
            </div>
            {phase === "recalculating" && (
              <p
                className="flex items-center gap-2 text-xs text-muted-foreground"
                role="status"
              >
                <Loader2 className="size-3.5 animate-spin" />
                Your thresholds changed · updating zones, load and workout types
                of your history…
              </p>
            )}
            {recomputeError && (
              <p
                className="flex items-center gap-2 text-xs text-destructive"
                role="alert"
              >
                <AlertOctagon className="size-3.5" />
                History not recalculated. Run it from Settings → Athlete & zones
                → Save & recalculate.
              </p>
            )}
            <ul className="max-h-64 divide-y overflow-auto rounded-lg border text-sm">
              {jobs.map((j) => (
                <JobRow key={j.id} job={j} onNavigate={() => setOpen(false)} />
              ))}
            </ul>
          </div>
        )}

        <DialogFooter>
          <Button
            variant="outline"
            disabled={running}
            onClick={() => setOpen(false)}
          >
            {phase === "uploading"
              ? "Uploading…"
              : phase === "recalculating"
                ? "Recalculating…"
                : "Close"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function JobRow({ job, onNavigate }: { job: Job; onNavigate: () => void }) {
  const results = job.results.length ? job.results : null
  return (
    <li className="flex flex-col gap-1 px-3 py-2">
      <div className="flex items-center gap-2">
        {job.status === "queued" && (
          <CircleDashed className="size-4 text-muted-foreground" />
        )}
        {job.status === "uploading" && (
          <Loader2 className="size-4 animate-spin" />
        )}
        {job.status === "failed" && (
          <AlertOctagon className="size-4 text-[#dc3c3d]" />
        )}
        {job.status === "done" && (
          <CheckCircle2 className="size-4 text-[#0aac23]" />
        )}
        <span className="truncate font-medium">{job.file.name}</span>
        <span className="ml-auto shrink-0 text-xs text-muted-foreground">
          {(job.file.size / 1024 / 1024).toFixed(1)} MB
        </span>
      </div>
      {job.error && <p className="pl-6 text-xs text-[#dc3c3d]">{job.error}</p>}
      {results?.map((r, i) => (
        <div
          key={`${r.filename}-${i}`}
          className="flex items-center gap-2 pl-6 text-xs"
        >
          {r.status === "created" && (
            <CheckCircle2 className="size-3.5 text-[#0aac23]" />
          )}
          {r.status === "duplicate" && (
            <Copy className="size-3.5 text-muted-foreground" />
          )}
          {r.status === "error" && (
            <AlertOctagon className="size-3.5 text-[#dc3c3d]" />
          )}
          <span className="capitalize">{r.status}</span>
          {r.message && (
            <span className="truncate text-muted-foreground">{r.message}</span>
          )}
          {r.activity_id && (
            <Link
              to="/activities/$activityId"
              params={{ activityId: r.activity_id }}
              onClick={onNavigate}
              className="ml-auto text-primary underline-offset-2 hover:underline"
            >
              Open
            </Link>
          )}
        </div>
      ))}
    </li>
  )
}
