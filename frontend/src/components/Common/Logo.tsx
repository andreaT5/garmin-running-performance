import { Link } from "@tanstack/react-router"

import { cn } from "@/lib/utils"

interface LogoProps {
  variant?: "full" | "icon" | "responsive"
  className?: string
  asLink?: boolean
}

export const APP_NAME = "Running Performance"

/** App mark: a telemetry trace inside a rounded tile (theme-aware via currentColor). */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      className={cn("size-6 shrink-0", className)}
      role="img"
      aria-label={APP_NAME}
    >
      <rect width="32" height="32" rx="8" className="fill-primary" />
      <path
        d="M5 20.5h5l2.6-7 4 12 3.2-15 2.4 10H27"
        fill="none"
        className="stroke-primary-foreground"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

function Wordmark({ className }: { className?: string }) {
  return (
    <span className={cn("flex items-center gap-2", className)}>
      <LogoMark />
      <span className="flex flex-col leading-none">
        <span className="text-sm font-bold tracking-tight">Running</span>
        <span className="text-[11px] font-medium uppercase tracking-[0.18em] text-muted-foreground">
          Performance
        </span>
      </span>
    </span>
  )
}

export function Logo({
  variant = "full",
  className,
  asLink = true,
}: LogoProps) {
  const content =
    variant === "responsive" ? (
      <>
        <Wordmark
          className={cn("group-data-[collapsible=icon]:hidden", className)}
        />
        <LogoMark
          className={cn(
            "hidden group-data-[collapsible=icon]:block",
            className,
          )}
        />
      </>
    ) : variant === "full" ? (
      <Wordmark className={className} />
    ) : (
      <LogoMark className={className} />
    )

  if (!asLink) return content
  return <Link to="/">{content}</Link>
}
