import { createContext, useContext, useSyncExternalStore } from "react"

export type CursorSource = "chart" | "map" | "external"

/**
 * Tiny external store shared by every telemetry view of one activity.
 * Hover updates happen at pointer frequency, so only the components that
 * subscribe (readout, map marker, scatter cursor) re-render.
 */
export class TelemetryStore {
  index: number | null = null
  source: CursorSource = "chart"
  range: [number, number] | null = null
  private listeners = new Set<() => void>()
  private zoomListeners = new Set<(range: [number, number] | null) => void>()
  private frame = 0
  private pending: { index: number | null; source: CursorSource } | null = null

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  private emit() {
    for (const l of this.listeners) l()
  }

  /** Throttled to one update per animation frame. */
  setIndex(index: number | null, source: CursorSource = "chart") {
    this.pending = { index, source }
    if (this.frame) return
    this.frame = requestAnimationFrame(() => {
      this.frame = 0
      const p = this.pending
      this.pending = null
      if (!p || (p.index === this.index && p.source === this.source)) return
      this.index = p.index
      this.source = p.source
      this.emit()
    })
  }

  setRange(range: [number, number] | null) {
    const same =
      range === this.range ||
      (range &&
        this.range &&
        range[0] === this.range[0] &&
        range[1] === this.range[1])
    if (same) return
    this.range = range
    this.emit()
  }

  /** Ask the chart to zoom to a sample range (null = reset). */
  requestZoom(range: [number, number] | null) {
    for (const l of this.zoomListeners) l(range)
  }

  onZoomRequest(listener: (range: [number, number] | null) => void) {
    this.zoomListeners.add(listener)
    return () => {
      this.zoomListeners.delete(listener)
    }
  }
}

export const TelemetryContext = createContext<TelemetryStore | null>(null)

export function useTelemetryStore(): TelemetryStore {
  const store = useContext(TelemetryContext)
  if (!store) throw new Error("TelemetryContext missing")
  return store
}

export function useCursor(): { index: number | null; source: CursorSource } {
  const store = useTelemetryStore()
  const index = useSyncExternalStore(store.subscribe, () => store.index)
  const source = useSyncExternalStore(store.subscribe, () => store.source)
  return { index, source }
}

export function useRange(): [number, number] | null {
  const store = useTelemetryStore()
  return useSyncExternalStore(store.subscribe, () => store.range)
}
