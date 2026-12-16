import { Button } from "@/components/ui/button"
import { ButtonGroup } from "@/components/ui/button-group"
import { cn } from "@/lib/utils"

interface Option<T extends string> {
  value: T
  label: React.ReactNode
  title?: string
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  size = "sm",
  ariaLabel,
}: {
  value: T
  options: Option<T>[]
  onChange: (v: T) => void
  size?: "sm" | "default"
  ariaLabel?: string
}) {
  return (
    <ButtonGroup aria-label={ariaLabel}>
      {options.map((o) => (
        <Button
          key={o.value}
          type="button"
          size={size}
          variant="outline"
          title={o.title}
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={cn(
            value === o.value &&
              "bg-accent text-accent-foreground dark:bg-input/60 font-semibold",
          )}
        >
          {o.label}
        </Button>
      ))}
    </ButtonGroup>
  )
}
