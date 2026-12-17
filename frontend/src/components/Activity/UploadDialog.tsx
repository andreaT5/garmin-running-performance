import { Link } from "@tanstack/react-router"
import {
  AlertOctagon,
  CheckCircle2,
  CircleDashed,
  Copy,
  FileArchive,
  FileUp,
  Loader2,
  MinusCircle,
  ShieldCheck,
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
import {
  type ExportProgress,
  type ExportScan,
  extractRuns,
  isGarminExport,
} from "@/lib/garmin-export"
import { cn } from "@/lib/utils"

type Status = "queued" | "uploading" | "done" | "failed"

interface Job {
  id: number
  file: File
  status: Status
  results: UploadResult[]
  error?: string
}

interface ExportJob {
  name: string
  progress: ExportProgress | null
  result?: ExportScan
  error?: string
}

const ACCEPT = [".tcx", ".fit", ".gz", ".zip"]
const SUFFIXES = [".tcx", ".tcx.gz", ".fit", ".fit.gz", ".zip"]
const CONCURRENCY = 3
const fmt = new Intl.NumberFormat()

function accepted(file: File) {
  const n = file.name.toLowerCase()
  return SUFFIXES.some((s) => n.endsWith(s))
}

/** Gzip plain TCX/FIT files in the browser (2–10× smaller uploads). */
async function maybeCompress(file: File): Promise<File> {
  const n = file.name.toLowerCase()
  if (
    !(n.endsWith(".tcx") || n.endsWith(".fit")) ||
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
  const [exportJob, setExportJob] = useState<ExportJob | null>(null)
  const scanning = !!exportJob && !exportJob.result && !exportJob.error
  const running = phase !== "idle" || scanning
  const abortScan = useRef<AbortController | null>(null)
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

  const enqueue = (files: File[]) => {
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

  const importExport = async (file: File) => {
    const controller = new AbortController()
    abortScan.current = controller
    setExportJob({ name: file.name, progress: null })
    try {
      const result = await extractRuns(
        file,
        (progress) => setExportJob((j) => j && { ...j, progress }),
        controller.signal,
      )
      setExportJob((j) => j && { ...j, result })
      enqueue(result.files)
    } catch (e) {
      const aborted = (e as Error)?.name === "AbortError"
      setExportJob((j) =>
        aborted ? null : j && { ...j, error: "Could not read this export ZIP" },
      )
    } finally {
      abortScan.current = null
    }
  }

  const addFiles = async (list: FileList | File[]) => {
    const files = Array.from(list).filter(accepted)
    const plain: File[] = []
    for (const file of files) {
      if (!scanning && (await isGarminExport(file))) void importExport(file)
      else plain.push(file)
    }
    enqueue(plain)
  }

  const all = jobs.flatMap((j) => j.results)
  const created = all.filter((r) => r.status === "created").length
  const dupes = all.filter((r) => r.status === "duplicate").length
  const skipped = all.filter((r) => r.status === "skipped").length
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
          setExportJob(null)
        }
      }}
    >
      <DialogTrigger asChild>
        {trigger ?? (
          <Button>
            <Upload className="size-4" /> Upload runs
          </Button>
        )}
      </DialogTrigger>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Upload activities</DialogTitle>
          <DialogDescription>
            Garmin <code>.tcx</code> or <code>.fit</code> files (also gzipped or
            in a <code>.zip</code>), or your{" "}
            <strong className="font-medium text-foreground">
              full Garmin account export
            </strong>
            . Only runs are imported; duplicates are detected automatically.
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
            void addFiles(e.dataTransfer.files)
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
            Up to 50 MB per file · Garmin export ZIPs of any size
          </span>
        </button>
        <p className="-mt-1 flex items-start gap-2 text-xs text-muted-foreground">
          <ShieldCheck className="mt-px size-3.5 shrink-0" />
          <span>
            Garmin export: in your Garmin account open Data Management → Export
            Your Data, then drop the ZIP you receive here. Runs are extracted in
            your browser: sleep, health and wellness files never leave this
            device.
          </span>
        </p>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPT.join(",")}
          className="hidden"
          data-testid="upload-input"
          onChange={(e) => {
            if (e.target.files) void addFiles(Array.from(e.target.files))
            e.target.value = ""
          }}
        />

        {exportJob && (
          <ExportPanel
            job={exportJob}
            onCancel={() => abortScan.current?.abort()}
          />
        )}

        {jobs.length > 0 && (
          <div className="flex flex-col gap-2">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>
                {done}/{jobs.length} files processed
              </span>
              <span className="tabular-nums">
                {created} new · {dupes} duplicates
                {skipped > 0 && ` · ${skipped} skipped`} · {errors} errors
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
            {scanning
              ? "Reading export…"
              : phase === "uploading"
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
          {r.status === "skipped" && (
            <MinusCircle className="size-3.5 text-muted-foreground" />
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

function ExportPanel({
  job,
  onCancel,
}: {
  job: ExportJob
  onCancel: () => void
}) {
  const p = job.progress
  const pct = p?.total ? (p.scanned / p.total) * 100 : 0
  const r = job.result
  return (
    <div
      className="flex flex-col gap-2 rounded-lg border bg-muted/30 px-3 py-2.5 text-sm"
      data-testid="garmin-export"
    >
      <div className="flex items-center gap-2">
        <FileArchive className="size-4 shrink-0 text-muted-foreground" />
        <span className="truncate font-medium">Garmin export</span>
        {!r && !job.error && (
          <Button
            variant="ghost"
            size="sm"
            className="ml-auto h-6 px-2 text-xs"
            onClick={onCancel}
          >
            Cancel
          </Button>
        )}
      </div>
      {job.error ? (
        <p className="text-xs text-destructive" role="alert">
          {job.error}
        </p>
      ) : r ? (
        <p className="text-xs text-muted-foreground" role="status">
          <span className="font-medium text-foreground">
            {fmt.format(r.files.length)} runs found
          </span>{" "}
          among {fmt.format(r.total)} files · {fmt.format(r.otherActivities)}{" "}
          other-sport activities and {fmt.format(r.nonActivities)}{" "}
          health/wellness files stayed on this device
          {r.unreadable > 0 && ` · ${fmt.format(r.unreadable)} unreadable`}
        </p>
      ) : (
        <>
          <p
            className="flex items-center gap-2 text-xs text-muted-foreground tabular-nums"
            role="status"
          >
            <Loader2 className="size-3.5 animate-spin" />
            {p
              ? `Scanning ${fmt.format(p.scanned)} / ${fmt.format(p.total)} files · ${fmt.format(p.runs)} runs found`
              : "Opening the archive…"}
          </p>
          <div className="h-1 overflow-hidden rounded-full bg-muted">
            <div
              className="h-full bg-primary/70 transition-all"
              style={{ width: `${pct}%` }}
            />
          </div>
        </>
      )}
    </div>
  )
}
