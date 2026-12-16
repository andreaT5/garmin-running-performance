import { Crosshair, Hand, RotateCcw } from "lucide-react"
import { useMemo, useState } from "react"

import type { ActivityStreams, LapPublic } from "@/client"
import { Segmented } from "@/components/Common/Segmented"
import type { ChartPalette, MetricKey } from "@/components/charts/palette"
import { Button } from "@/components/ui/button"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import type { Num } from "@/lib/telemetry"
import { cn } from "@/lib/utils"
import { CHANNEL_BY_KEY, CHANNELS } from "./channels"
import { Readout } from "./Readout"
import { useTelemetryStore } from "./store"
import { TelemetryChart, type XMode } from "./TelemetryChart"

const SMOOTHING = [
  { value: "1", label: "Raw" },
  { value: "3", label: "3 s" },
  { value: "5", label: "5 s" },
  { value: "10", label: "10 s" },
  { value: "30", label: "30 s" },
]

interface Props {
  streams: ActivityStreams
  laps: LapPublic[]
  available: MetricKey[]
  channels: MetricKey[]
  onChannelsChange: (c: MetricKey[]) => void
  values: Partial<Record<MetricKey, Num[]>>
  smoothing: number
  onSmoothingChange: (w: number) => void
  palette: ChartPalette
}

export function TelemetryPanel({
  streams,
  laps,
  available,
  channels,
  onChannelsChange,
  values,
  smoothing,
  onSmoothingChange,
  palette,
}: Props) {
  const store = useTelemetryStore()
  const [xMode, setXMode] = useState<XMode>("distance")
  const [selectMode, setSelectMode] = useState(true)

  const ordered = useMemo(
    () => CHANNELS.map((c) => c.key).filter((k) => channels.includes(k)),
    [channels],
  )

  const toggle = (key: MetricKey) => {
    if (channels.includes(key)) {
      if (channels.length > 1)
        onChannelsChange(channels.filter((k) => k !== key))
    } else {
      onChannelsChange([...channels, key])
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Segmented
          ariaLabel="X axis"
          value={xMode}
          onChange={setXMode}
          options={[
            { value: "distance", label: "Distance" },
            { value: "time", label: "Time" },
          ]}
        />
        <Segmented
          ariaLabel="Mouse drag mode"
          value={selectMode ? "select" : "pan"}
          onChange={(v) => setSelectMode(v === "select")}
          options={[
            {
              value: "select",
              label: <Crosshair className="size-4" />,
              title: "Drag to select a sector",
            },
            {
              value: "pan",
              label: <Hand className="size-4" />,
              title: "Drag to pan",
            },
          ]}
        />
        <Select
          value={String(smoothing)}
          onValueChange={(v) => onSmoothingChange(Number(v))}
        >
          <SelectTrigger size="sm" className="w-[120px]" aria-label="Smoothing">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {SMOOTHING.map((s) => (
              <SelectItem key={s.value} value={s.value}>
                Smooth: {s.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => store.requestZoom(null)}
        >
          <RotateCcw className="size-3.5" /> Reset zoom
        </Button>
        <div className="ml-auto flex flex-wrap gap-1.5">
          {available.map((key) => {
            const ch = CHANNEL_BY_KEY[key]
            const on = channels.includes(key)
            return (
              <button
                key={key}
                type="button"
                aria-pressed={on}
                onClick={() => toggle(key)}
                className={cn(
                  "flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors",
                  on
                    ? "bg-accent text-foreground dark:bg-input/50"
                    : "text-muted-foreground hover:bg-accent/50",
                )}
              >
                <span
                  aria-hidden
                  className="inline-block h-0.5 w-3 rounded-full"
                  style={{
                    background: on ? palette.metric[key] : "currentColor",
                  }}
                />
                {ch.label}
              </button>
            )
          })}
        </div>
      </div>

      <Readout
        streams={streams}
        laps={laps}
        channels={ordered}
        values={values}
        palette={palette}
      />

      <div className="rounded-lg border bg-card px-1 pt-1">
        <TelemetryChart
          streams={streams}
          laps={laps}
          channels={ordered}
          values={values}
          xMode={xMode}
          selectMode={selectMode}
          palette={palette}
        />
      </div>
      <p className="text-xs text-muted-foreground">
        Drag on the traces to zoom into a sector · wheel to zoom · shaded bands
        are laps · GAP = grade-adjusted pace.
      </p>
    </div>
  )
}
