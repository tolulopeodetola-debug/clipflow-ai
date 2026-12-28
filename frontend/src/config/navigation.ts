import { House, Layers, Clapperboard, ListChecks, CalendarDays, Zap, Settings, ChartNoAxesCombined } from "lucide-react";

export const navigation = [
  { title: "Home", href: "/", icon: House },
  { title: "Profiles", href: "/profiles", icon: Layers },
  { title: "Content", href: "/sources", icon: Clapperboard, tabs: [
    ["Sources", "/sources"], ["Discovery", "/discovery"], ["Processing", "/processing"], ["Clip library", "/clips"],
  ] },
  { title: "Review", href: "/reviews", icon: ListChecks, tabs: [
    ["Review queue", "/reviews"], ["Test crowd", "/panel"],
  ] },
  { title: "Publishing", href: "/schedule", icon: CalendarDays, tabs: [
    ["Schedule", "/schedule"], ["Accounts", "/accounts"],
  ] },
  { title: "Analytics", href: "/analytics", icon: ChartNoAxesCombined },
];
export const utilities = [
  { title: "Autopilot", href: "/autopilot", icon: Zap },
  { title: "Settings", href: "/settings", icon: Settings },
];

export function sectionFor(path: string) {
  return navigation.find(section => section.href === path || section.tabs?.some(([, url]) => url === path));
}
