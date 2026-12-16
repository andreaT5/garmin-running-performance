import { FaGithub } from "react-icons/fa"

import { APP_NAME } from "./Logo"

export function Footer() {
  const currentYear = new Date().getFullYear()

  return (
    <footer className="border-t py-4 px-6">
      <div className="flex flex-col items-center justify-between gap-4 sm:flex-row">
        <p className="text-muted-foreground text-sm">
          {APP_NAME} · {currentYear} · built on the Full Stack FastAPI Template
        </p>
        <a
          href="https://github.com/andreaT5/garmin-running-performance"
          target="_blank"
          rel="noopener noreferrer"
          aria-label="Source code on GitHub"
          className="text-muted-foreground hover:text-foreground transition-colors"
        >
          <FaGithub className="h-5 w-5" />
        </a>
      </div>
    </footer>
  )
}
