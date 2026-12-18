import { queryOptions, useQueryClient } from "@tanstack/react-query"

import {
  ActivitiesService,
  AnalyticsService,
  AthleteService,
  CoachService,
  GoalsService,
  PlansService,
  UtilsService,
} from "@/client"
import { TZ } from "@/lib/format"

export const activityQuery = (id: string) =>
  queryOptions({
    queryKey: ["activity", id],
    queryFn: async () =>
      (await ActivitiesService.readActivity({ path: { id } })).data,
  })

export const streamsQuery = (id: string) =>
  queryOptions({
    queryKey: ["activity", id, "streams"],
    queryFn: async () =>
      (await ActivitiesService.readActivityStreams({ path: { id } })).data,
    staleTime: Number.POSITIVE_INFINITY,
  })

export const overviewQuery = () =>
  queryOptions({
    queryKey: ["analytics", "overview"],
    queryFn: async () =>
      (await AnalyticsService.readOverview({ query: { tz: TZ } })).data,
  })

export const fitnessQuery = (days: number) =>
  queryOptions({
    queryKey: ["analytics", "fitness", days],
    queryFn: async () =>
      (await AnalyticsService.readFitness({ query: { days, tz: TZ } })).data,
  })

export const trendsQuery = (bucket: "week" | "month", start?: string) =>
  queryOptions({
    queryKey: ["analytics", "trends", bucket, start ?? null],
    queryFn: async () =>
      (await AnalyticsService.readTrends({ query: { bucket, start, tz: TZ } }))
        .data,
  })

export const recordsQuery = () =>
  queryOptions({
    queryKey: ["analytics", "records"],
    queryFn: async () =>
      (await AnalyticsService.readRecords({ query: { tz: TZ } })).data,
  })

export const pointsQuery = (start?: string) =>
  queryOptions({
    queryKey: ["analytics", "points", start ?? null],
    queryFn: async () =>
      (await AnalyticsService.readActivityPoints({ query: { start, tz: TZ } }))
        .data,
  })

export const goalsQuery = () =>
  queryOptions({
    queryKey: ["goals"],
    queryFn: async () =>
      (await GoalsService.readGoals({ query: { tz: TZ } })).data,
  })

export const profileQuery = () =>
  queryOptions({
    queryKey: ["athlete", "profile"],
    queryFn: async () => (await AthleteService.readProfile()).data,
  })

export const coachStatusQuery = () =>
  queryOptions({
    queryKey: ["coach", "status"],
    queryFn: async () => (await CoachService.readStatus()).data,
    staleTime: 60_000,
  })

export const coachThreadsQuery = (activityId?: string) =>
  queryOptions({
    queryKey: ["coach", "threads", activityId ?? "all"],
    queryFn: async () =>
      (
        await CoachService.readThreads({
          query: activityId ? { activity_id: activityId } : {},
        })
      ).data,
  })

export const coachThreadQuery = (id: string) =>
  queryOptions({
    queryKey: ["coach", "thread", id],
    queryFn: async () => (await CoachService.readThread({ path: { id } })).data,
  })

export const publicConfigQuery = () =>
  queryOptions({
    queryKey: ["config"],
    queryFn: async () => (await UtilsService.publicConfig()).data,
    staleTime: 5 * 60_000,
  })

export const planStatusQuery = () =>
  queryOptions({
    queryKey: ["plans", "status"],
    queryFn: async () => (await PlansService.readStatus()).data,
  })

export const plansQuery = () =>
  queryOptions({
    queryKey: ["plans", "list"],
    queryFn: async () => (await PlansService.readPlans()).data,
  })

export const planInvitationsQuery = () =>
  queryOptions({
    queryKey: ["plans", "invitations"],
    queryFn: async () => (await PlansService.readInvitations()).data,
  })

export const planQuery = (id: string) =>
  queryOptions({
    queryKey: ["plans", "plan", id],
    queryFn: async () =>
      (await PlansService.readPlan({ path: { id }, query: { tz: TZ } })).data,
  })

/** Everything derived from the activity set must refresh after a mutation. */
export function useInvalidateAll() {
  const qc = useQueryClient()
  return () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: ["activities"] }),
      qc.invalidateQueries({ queryKey: ["activity"] }),
      qc.invalidateQueries({ queryKey: ["analytics"] }),
      qc.invalidateQueries({ queryKey: ["goals"] }),
      qc.invalidateQueries({ queryKey: ["athlete"] }),
      qc.invalidateQueries({ queryKey: ["plans"] }),
    ])
}
