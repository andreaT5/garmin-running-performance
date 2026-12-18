import { createContext, useContext } from "react"

import type { PlanWorkoutView } from "@/client"

/** The running partner's name on a shared plan (null on a solo plan). */
export const PartnerContext = createContext<string | null>(null)

export const usePartnerName = () => useContext(PartnerContext)

/** "Giorgia ran it" / "Giorgia missed it", for past and today's sessions. */
export function partnerText(
  name: string | null,
  status: PlanWorkoutView["partner_status"],
): string | null {
  if (!name || !status) return null
  if (status === "done") return `${name} ran it`
  if (status === "missed") return `${name} missed it`
  return null
}
