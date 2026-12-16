import "leaflet/dist/leaflet.css"

import L from "leaflet"
import { useEffect, useMemo, useRef } from "react"
import {
  CircleMarker,
  MapContainer,
  Polyline,
  TileLayer,
  useMap,
  useMapEvents,
} from "react-leaflet"

import type { ActivityStreams } from "@/client"
import type { ChartPalette } from "@/components/charts/palette"
import { useTheme } from "@/components/theme-provider"
import type { Num } from "@/lib/telemetry"
import { cn } from "@/lib/utils"
import { useCursor, useRange, useTelemetryStore } from "./store"

// Default: OpenStreetMap tiles (no key; fine for personal use, see the OSM
// tile usage policy). Set VITE_MAP_TILES_LIGHT / _DARK to use a commercial
// provider in production. Without a dedicated dark URL, dark mode applies a
// CSS filter to the light tiles.
const OSM_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
const TILE_LIGHT = import.meta.env.VITE_MAP_TILES_LIGHT ?? OSM_URL
const TILE_DARK = import.meta.env.VITE_MAP_TILES_DARK
const ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'

export type LatLng = [number, number]

/** Valid GPS samples: positions and their stream indices. */
export function trackPoints(s: ActivityStreams): {
  pts: LatLng[]
  idx: number[]
} {
  const pts: LatLng[] = []
  const idx: number[] = []
  const lat = s.latitude ?? []
  const lon = s.longitude ?? []
  for (let i = 0; i < lat.length; i++) {
    const a = lat[i]
    const b = lon[i]
    if (a != null && b != null) {
      pts.push([a, b])
      idx.push(i)
    }
  }
  return { pts, idx }
}

export function divergingBins(p: ChartPalette): string[] {
  return [...p.diverging.neg, p.diverging.mid, ...p.diverging.pos]
}

/** Colour every sample by its deviation from the activity median. */
function colourSegments(
  pts: LatLng[],
  idx: number[],
  values: Num[] | undefined,
  invert: boolean,
  bins: string[],
): Array<{ color: string; points: LatLng[] }> {
  if (!values) return [{ color: bins[3], points: pts }]
  const v = idx.map((i) => values[i]).filter((x): x is number => x != null)
  if (v.length < 2) return [{ color: bins[3], points: pts }]
  const sorted = [...v].sort((a, b) => a - b)
  const q = (f: number) => sorted[Math.floor(f * (sorted.length - 1))]
  const median = q(0.5)
  const spread = Math.max((q(0.9) - q(0.1)) / 2, 1e-6)
  const out: Array<{ color: string; points: LatLng[] }> = []
  let current: { color: string; points: LatLng[] } | null = null
  for (let k = 0; k < pts.length; k++) {
    const raw = values[idx[k]]
    let bin = 3
    if (raw != null) {
      const t = ((invert ? -1 : 1) * (raw - median)) / spread
      bin = Math.max(-3, Math.min(3, Math.round(t / 0.5))) + 3
    }
    const color = bins[bin]
    if (!current || current.color !== color) {
      const prev: LatLng[] = current
        ? [current.points[current.points.length - 1]]
        : []
      current = { color, points: [...prev, pts[k]] }
      out.push(current)
    } else {
      current.points.push(pts[k])
    }
  }
  return out
}

interface TrackMapProps {
  streams: ActivityStreams
  values?: Num[]
  invert?: boolean
  palette: ChartPalette
  className?: string
}

export function TrackMap({
  streams,
  values,
  invert = false,
  palette,
  className,
}: TrackMapProps) {
  const { resolvedTheme } = useTheme()
  const { pts, idx } = useMemo(() => trackPoints(streams), [streams])
  const bins = useMemo(() => divergingBins(palette), [palette])
  const segments = useMemo(
    () => colourSegments(pts, idx, values, invert, bins),
    [pts, idx, values, invert, bins],
  )
  const bounds = useMemo(
    () => L.latLngBounds(pts.map((p) => L.latLng(p[0], p[1]))),
    [pts],
  )

  if (pts.length < 2) {
    return (
      <div
        className={cn(
          "flex items-center justify-center rounded-lg border border-dashed text-sm text-muted-foreground",
          className,
        )}
      >
        No GPS data for this activity
      </div>
    )
  }

  const casing = resolvedTheme === "dark" ? "#000000" : "#ffffff"
  return (
    <div
      className={cn("relative overflow-hidden rounded-lg border", className)}
    >
      <MapContainer
        bounds={bounds}
        boundsOptions={{ padding: [24, 24] }}
        preferCanvas
        scrollWheelZoom
        attributionControl
        className="h-full w-full"
        style={{ background: palette.surface }}
      >
        <TileLayer
          key={resolvedTheme}
          url={resolvedTheme === "dark" && TILE_DARK ? TILE_DARK : TILE_LIGHT}
          attribution={ATTRIBUTION}
          className={
            resolvedTheme === "dark" && !TILE_DARK
              ? "map-tiles-dark"
              : "map-tiles-light"
          }
        />
        <Polyline
          positions={pts}
          pathOptions={{ color: casing, weight: 8, opacity: 0.75 }}
        />
        {segments.map((seg, k) => (
          <Polyline
            key={k}
            positions={seg.points}
            pathOptions={{
              color: seg.color,
              weight: 4.5,
              opacity: 1,
              lineCap: "round",
            }}
          />
        ))}
        <SelectedRange streams={streams} color={palette.text} />
        <CircleMarker
          center={pts[0]}
          radius={6}
          pathOptions={{
            color: casing,
            weight: 2,
            fillColor: palette.status.good,
            fillOpacity: 1,
          }}
        />
        <CircleMarker
          center={pts[pts.length - 1]}
          radius={6}
          pathOptions={{
            color: casing,
            weight: 2,
            fillColor: palette.status.critical,
            fillOpacity: 1,
          }}
        />
        <HoverSync
          pts={pts}
          idx={idx}
          streams={streams}
          color={palette.text}
          casing={casing}
        />
      </MapContainer>
    </div>
  )
}

/** Highlights the zoomed sector and fits the map to it. */
function SelectedRange({
  streams,
  color,
}: {
  streams: ActivityStreams
  color: string
}) {
  const range = useRange()
  const map = useMap()
  const pts = useMemo(() => {
    if (!range) return null
    const out: LatLng[] = []
    for (let i = range[0]; i <= range[1]; i++) {
      const a = streams.latitude?.[i]
      const b = streams.longitude?.[i]
      if (a != null && b != null) out.push([a, b])
    }
    return out.length > 1 ? out : null
  }, [range, streams])

  useEffect(() => {
    if (pts)
      map.flyToBounds(L.latLngBounds(pts), { padding: [32, 32], duration: 0.4 })
  }, [pts, map])

  if (!pts) return null
  return (
    <Polyline
      positions={pts}
      pathOptions={{ color, weight: 2, opacity: 0.9, dashArray: "6 6" }}
    />
  )
}

/** Bidirectional cursor sync: chart hover moves the marker, map hover moves the chart cursor. */
function HoverSync({
  pts,
  idx,
  streams,
  color,
  casing,
}: {
  pts: LatLng[]
  idx: number[]
  streams: ActivityStreams
  color: string
  casing: string
}) {
  const store = useTelemetryStore()
  const { index } = useCursor()
  const map = useMap()
  const markerRef = useRef<L.CircleMarker | null>(null)

  useEffect(() => {
    const marker = markerRef.current
    if (!marker) return
    if (index == null) {
      marker.setStyle({ opacity: 0, fillOpacity: 0 })
      return
    }
    const a = streams.latitude?.[index]
    const b = streams.longitude?.[index]
    if (a == null || b == null) return
    marker.setLatLng([a, b])
    marker.setStyle({ opacity: 1, fillOpacity: 1 })
  }, [index, streams])

  useMapEvents({
    mousemove(e) {
      const { lat, lng } = e.latlng
      const cos = Math.cos((lat * Math.PI) / 180)
      let best = -1
      let bestD = Number.POSITIVE_INFINITY
      for (let k = 0; k < pts.length; k++) {
        const dy = pts[k][0] - lat
        const dx = (pts[k][1] - lng) * cos
        const d = dx * dx + dy * dy
        if (d < bestD) {
          bestD = d
          best = k
        }
      }
      if (best < 0) return
      const px = map.latLngToContainerPoint(pts[best])
      if (px.distanceTo(e.containerPoint) > 28) {
        if (store.source === "map") store.setIndex(null, "map")
        return
      }
      store.setIndex(idx[best], "map")
    },
    mouseout() {
      store.setIndex(null, "map")
    },
  })

  return (
    <CircleMarker
      ref={markerRef}
      center={pts[0]}
      radius={7}
      pathOptions={{
        color: casing,
        weight: 3,
        fillColor: color,
        fillOpacity: 0,
        opacity: 0,
      }}
    />
  )
}

export function MapLegend({
  palette,
  lowLabel,
  highLabel,
}: {
  palette: ChartPalette
  lowLabel: string
  highLabel: string
}) {
  const bins = divergingBins(palette)
  return (
    <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
      <span>{lowLabel}</span>
      <span className="flex h-2 overflow-hidden rounded-full">
        {bins.map((c) => (
          <span key={c} className="block h-2 w-4" style={{ background: c }} />
        ))}
      </span>
      <span>{highLabel}</span>
      <span className="ml-1">vs activity median</span>
    </div>
  )
}
