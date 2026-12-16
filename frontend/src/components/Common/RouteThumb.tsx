/** Tiny SVG of the route outline (from the stored route preview). */
export function RouteThumb({
  points,
  size = 36,
  color = "currentColor",
}: {
  points?: Array<Array<number>> | null
  size?: number
  color?: string
}) {
  if (!points || points.length < 2) {
    return (
      <span
        className="inline-block rounded bg-muted"
        style={{ width: size, height: size }}
      />
    )
  }
  const lats = points.map((p) => p[0])
  const lons = points.map((p) => p[1])
  const minLat = Math.min(...lats)
  const maxLat = Math.max(...lats)
  const minLon = Math.min(...lons)
  const maxLon = Math.max(...lons)
  const cos = Math.cos((((minLat + maxLat) / 2) * Math.PI) / 180)
  const w = (maxLon - minLon) * cos || 1e-6
  const h = maxLat - minLat || 1e-6
  const scale = (size - 6) / Math.max(w, h)
  const ox = (size - w * scale) / 2
  const oy = (size - h * scale) / 2
  const d = points
    .map((p, i) => {
      const x = ox + (p[1] - minLon) * cos * scale
      const y = oy + (maxLat - p[0]) * scale
      return `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join("")
  return (
    <svg
      width={size}
      height={size}
      viewBox={`0 0 ${size} ${size}`}
      aria-hidden
      className="shrink-0"
    >
      <path
        d={d}
        fill="none"
        stroke={color}
        strokeWidth={1.6}
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  )
}
