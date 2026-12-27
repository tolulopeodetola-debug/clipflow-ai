import {
  LayoutDashboard,
  Layers,
  FolderOpen,
  ListVideo,
  Clapperboard,
  ListChecks,
  Gavel,
  TrendingUp,
  CalendarDays,
  Zap,
  Users,
  ChartNoAxesCombined,
  Settings,
} from "lucide-react";

export const navigation = [
  {
    label: "Workspace",
    items: [
      {
        title: "Profiles",
        href: "/profiles",
        icon: Layers,
        available: true,
      },
      {
        title: "Overview",
        href: "/",
        icon: LayoutDashboard,
        available: true,
      },
      {
        title: "Sources",
        href: "/sources",
        icon: FolderOpen,
        available: true,
      },
      {
        title: "Processing",
        href: "/processing",
        icon: ListVideo,
        available: true,
      },
      {
        title: "Clip library",
        href: "/clips",
        icon: Clapperboard,
        available: true,
      },
      {
        title: "Review queue",
        href: "/reviews",
        icon: ListChecks,
        available: true,
      },
      {
        title: "Test crowd",
        href: "/panel",
        icon: Gavel,
        available: true,
      },
    ],
  },
  {
    label: "Automation",
    items: [
      {
        title: "Discovery",
        href: "/discovery",
        icon: TrendingUp,
        available: true,
      },
      {
        title: "Schedule",
        href: "/schedule",
        icon: CalendarDays,
        available: true,
      },
      {
        title: "Autopilot",
        href: "/autopilot",
        icon: Zap,
        available: true,
      },
      {
        title: "Accounts",
        href: "/accounts",
        icon: Users,
        available: true,
      },
      {
        title: "Analytics",
        href: "/analytics",
        icon: ChartNoAxesCombined,
        available: true,
      },
    ],
  },
  {
    label: "Administration",
    items: [
      {
        title: "Settings",
        href: "/settings",
        icon: Settings,
        available: true,
      },
    ],
  },
];
