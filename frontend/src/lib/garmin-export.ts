/**
 * Garmin account export ("Export your data") import, done in the browser.
 *
 * The export is a ZIP with nested ZIPs of every file the account ever
 * synced: activities, but also thousands of monitoring, sleep, HRV, ECG and
 * settings files. We open it lazily with zip.js (central directory + slices,
 * so multi-GB exports never sit in memory), triage each FIT header locally and
 * hand back only the running activities. Health and wellness data never leave
 * the device.
 */
import { mayBeRun, scanFit } from "@/lib/fit-scan"

type ZipModule = typeof import("@zip.js/zip.js")
type Entry = import("@zip.js/zip.js").Entry
type FileEntry = import("@zip.js/zip.js").FileEntry

export interface ExportProgress {
  scanned: number
  total: number
  runs: number
}

export interface ExportScan {
  files: File[]
  total: number
  /** Activities of other sports (cycling, strength, …) left out. */
  otherActivities: number
  /** Monitoring, sleep, settings… files left out. */
  nonActivities: number
  unreadable: number
}

let zipModule: Promise<ZipModule> | null = null

function loadZip(): Promise<ZipModule> {
  zipModule ??= import("@zip.js/zip.js").then((zip) => {
    // Native (De)CompressionStream: no worker or wasm to ship and serve
    zip.configure({ useWebWorkers: false, useCompressionStream: true })
    return zip
  })
  return zipModule
}

const isFileEntry = (e: Entry): e is FileEntry => !e.directory
const lower = (e: Entry) => e.filename.toLowerCase()

export async function isGarminExport(file: File): Promise<boolean> {
  if (!file.name.toLowerCase().endsWith(".zip")) return false
  const zip = await loadZip()
  const reader = new zip.ZipReader(new zip.BlobReader(file))
  try {
    const entries = await reader.getEntries()
    return entries.some((e) => e.filename.startsWith("DI_CONNECT/"))
  } catch {
    return false
  } finally {
    await reader.close()
  }
}

/** `<account email>_<activity id>.fit` → `garmin-<activity id>.fit`. */
export function exportFileName(path: string): string {
  const base = path.split("/").pop() ?? path
  const stem = base.replace(/\.fit$/i, "")
  const id = stem.includes("_") ? stem.split("_").pop() : stem
  const safe = (id ?? "activity").replace(/[^A-Za-z0-9-]/g, "") || "activity"
  return `garmin-${safe}.fit`
}

async function pool<T>(
  items: T[],
  size: number,
  fn: (item: T) => Promise<void>,
): Promise<void> {
  let next = 0
  const worker = async () => {
    while (next < items.length) await fn(items[next++])
  }
  await Promise.all(
    Array.from({ length: Math.min(size, items.length) }, worker),
  )
}

export async function extractRuns(
  file: File,
  onProgress: (p: ExportProgress) => void,
  signal?: AbortSignal,
): Promise<ExportScan> {
  const zip = await loadZip()
  const outer = new zip.ZipReader(new zip.BlobReader(file))
  const readers = [outer]
  const result: ExportScan = {
    files: [],
    total: 0,
    otherActivities: 0,
    nonActivities: 0,
    unreadable: 0,
  }
  try {
    const entries = (await outer.getEntries()).filter(isFileEntry)
    // FIT files live in nested ZIPs (DI-Connect-Uploaded-Files/…_PartN.zip);
    // accept loose ones too for hand-made bundles.
    const fits: FileEntry[] = entries.filter((e) => lower(e).endsWith(".fit"))
    for (const inner of entries.filter((e) => lower(e).endsWith(".zip"))) {
      if (!lower(inner).includes("uploaded-files")) continue
      const blob = await inner.getData(new zip.BlobWriter())
      const reader = new zip.ZipReader(new zip.BlobReader(blob))
      readers.push(reader)
      const innerEntries = await reader.getEntries()
      fits.push(
        ...innerEntries
          .filter(isFileEntry)
          .filter((e) => lower(e).endsWith(".fit")),
      )
    }
    result.total = fits.length
    let scanned = 0
    let lastReport = 0
    onProgress({ scanned, total: fits.length, runs: 0 })
    const seen = new Set<string>()

    await pool(fits, 8, async (entry) => {
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError")
      try {
        // A FIT activity is never this small; skip without decompressing
        if ((entry.uncompressedSize ?? 0) < 64) {
          result.nonActivities++
          return
        }
        const bytes = await entry.getData(new zip.Uint8ArrayWriter())
        const summary = scanFit(bytes)
        if (!summary) result.unreadable++
        else if (mayBeRun(summary)) {
          const name = exportFileName(entry.filename)
          if (!seen.has(name)) {
            seen.add(name)
            result.files.push(
              new File([bytes], name, { type: "application/vnd.ant.fit" }),
            )
          }
        } else if (summary.fileType === 4) result.otherActivities++
        else result.nonActivities++
      } catch {
        result.unreadable++
      } finally {
        scanned++
        const now = performance.now()
        if (now - lastReport > 100 || scanned === fits.length) {
          lastReport = now
          onProgress({ scanned, total: fits.length, runs: result.files.length })
        }
      }
    })
    // Oldest first: the history (and the estimated thresholds) build up in order
    result.files.sort((a, b) =>
      a.name.localeCompare(b.name, undefined, { numeric: true }),
    )
    return result
  } finally {
    await Promise.allSettled(readers.map((r) => r.close()))
  }
}
