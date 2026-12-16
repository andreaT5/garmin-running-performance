import { createFileRoute } from "@tanstack/react-router"

import AthleteProfile from "@/components/UserSettings/AthleteProfile"
import ChangePassword from "@/components/UserSettings/ChangePassword"
import DeleteAccount from "@/components/UserSettings/DeleteAccount"
import UserInformation from "@/components/UserSettings/UserInformation"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import useAuth from "@/hooks/useAuth"

const tabsConfig = [
  { value: "my-profile", title: "My profile", component: UserInformation },
  { value: "athlete", title: "Athlete & zones", component: AthleteProfile },
  { value: "password", title: "Password", component: ChangePassword },
  { value: "danger-zone", title: "Danger zone", component: DeleteAccount },
]

const TAB_VALUES = tabsConfig.map((t) => t.value)

export const Route = createFileRoute("/_layout/settings")({
  component: UserSettings,
  validateSearch: (s: Record<string, unknown>): { tab?: string } => ({
    tab:
      typeof s.tab === "string" && TAB_VALUES.includes(s.tab)
        ? s.tab
        : undefined,
  }),
  head: () => ({
    meta: [
      {
        title: "Settings - Running Performance",
      },
    ],
  }),
})

function UserSettings() {
  const { user: currentUser } = useAuth()
  const { tab: activeTab } = Route.useSearch()
  const navigate = Route.useNavigate()
  const finalTabs = currentUser?.is_superuser
    ? tabsConfig.slice(0, 4)
    : tabsConfig

  if (!currentUser) {
    return null
  }

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">User Settings</h1>
        <p className="text-muted-foreground">
          Manage your account settings and preferences
        </p>
      </div>

      <Tabs
        value={activeTab ?? "my-profile"}
        onValueChange={(v) =>
          navigate({
            search: { tab: v === "my-profile" ? undefined : v },
            replace: true,
          })
        }
      >
        <TabsList>
          {finalTabs.map((tab) => (
            <TabsTrigger key={tab.value} value={tab.value}>
              {tab.title}
            </TabsTrigger>
          ))}
        </TabsList>
        {finalTabs.map((tab) => (
          <TabsContent key={tab.value} value={tab.value}>
            <tab.component />
          </TabsContent>
        ))}
      </Tabs>
    </div>
  )
}
