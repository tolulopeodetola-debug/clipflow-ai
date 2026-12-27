"use client";

import {
  Menu,
  CircleUserRound,
  Layers,
} from "lucide-react";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import {
  getActiveProfileSlug,
  PROFILE_CHANGE_EVENT,
  setActiveProfileSlug,
} from "@/lib/profile-store";

import {
  Sheet,
  SheetContent,
  SheetTitle,
} from "@/components/ui/sheet";

import { Sidebar } from "./sidebar";

import {
  useBackendHealth,
} from "@/hooks/use-dashboard";

export function AppShell({
  children,
}: {
  children: React.ReactNode;
}) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [activeSlug, setActiveSlug] = useState<string>(() => getActiveProfileSlug());
  const queryClient = useQueryClient();

  useEffect(() => {
    const sync = (event: Event) => {
      const nextSlug =
        event instanceof CustomEvent && typeof event.detail === "string"
          ? event.detail
          : getActiveProfileSlug();
      setActiveSlug(nextSlug);
      void queryClient.resetQueries();
    };
    window.addEventListener(PROFILE_CHANGE_EVENT, sync);
    return () => window.removeEventListener(PROFILE_CHANGE_EVENT, sync);
  }, [queryClient]);

  const profilesQuery = useQuery({
    queryKey: ["profiles"],
    queryFn: ({ signal }) =>
      apiRequest<{
        profiles: {
          id: string;
          name: string;
          slug: string;
          category: string;
          niche: string;
          status: string;
          stats: { connected_accounts_count: number; destinations_count: number };
        }[];
      }>("/profiles", { signal }),
    refetchInterval: 60000,
    retry: false,
  });

  const activeProfile =
    profilesQuery.data?.profiles.find((p) => p.slug === activeSlug);

  useEffect(() => {
    let nextUpdate = 0;
    function recordActivity(event: Event) {
      // Only send a presence signal. Never capture keys, positions or field values.
      if (!event.isTrusted || Date.now() < nextUpdate) return;
      nextUpdate = Date.now() + 60_000;
      void apiRequest("/operations/activity", { method: "POST" }).catch(() => {
        nextUpdate = Date.now() + 5_000;
      });
    }
    window.addEventListener("pointerdown", recordActivity);
    window.addEventListener("keydown", recordActivity);
    return () => {
      window.removeEventListener("pointerdown", recordActivity);
      window.removeEventListener("keydown", recordActivity);
    };
  }, []);

  const health = useBackendHealth();
  const opsHealth = useQuery({
    queryKey: ["ops-health"],
    queryFn: ({ signal }) =>
      apiRequest<{
        autopilot_enabled: boolean;
        autopilot_configured: boolean;
        schema_revision: string | null;
        pending_reviews: number;
        active_alert_count?: number;
      }>("/operations/health", { signal }),
    refetchInterval: 30000,
    retry: false,
  });

  const connected =
    !health.isError &&
    health.data?.status === "healthy";

  const status = health.isPending
    ? "Connecting"
    : connected
      ? "API connected"
      : "API unavailable";

  return (
    <div className="min-h-screen bg-[#101014] text-zinc-100">

      <div className="fixed inset-y-0 left-0 z-40 hidden lg:block">
        <Sidebar />
      </div>

      <Sheet
        open={mobileOpen}
        onOpenChange={setMobileOpen}
      >
        <SheetContent
          side="left"
          className="w-64 border-zinc-800 bg-zinc-950 p-0"
        >
          <SheetTitle className="sr-only">
            Navigation
          </SheetTitle>

          <Sidebar
            onNavigate={() => setMobileOpen(false)}
          />
        </SheetContent>
      </Sheet>

      <div className="lg:pl-64">

        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-zinc-800 bg-[#101014]/95 px-3 backdrop-blur sm:px-5">

          <div className="flex min-w-0 items-center gap-2 sm:gap-3">
            <button
              type="button"
              aria-label="Open navigation"
              onClick={() => setMobileOpen(true)}
              className="rounded-lg p-2 hover:bg-zinc-800 lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>

            <div className="flex min-w-0 items-center gap-2">
              <Layers className="hidden h-4 w-4 shrink-0 text-indigo-400 sm:block" />
              <select
                aria-label="Active content profile"
                title={activeProfile && `${activeProfile.name} · ${activeProfile.category} (${activeProfile.stats.connected_accounts_count}/${activeProfile.stats.destinations_count} accounts)`}
                value={activeProfile?.slug ?? activeSlug}
                onChange={(e) => setActiveProfileSlug(e.target.value)}
                className="min-w-0 max-w-[240px] truncate rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-sm text-zinc-100 outline-none focus:border-indigo-500"
              >
                {!activeProfile && activeSlug !== "default" && (
                  <option value={activeSlug} disabled>{activeSlug} · {profilesQuery.isPending ? "Loading" : "Unavailable"}</option>
                )}
                {(profilesQuery.data?.profiles ?? [
                  { slug: "default", name: "Default Workspace", category: "Workspace", stats: { connected_accounts_count: 0, destinations_count: 0 } },
                ]).map((p) => (
                  <option key={p.slug} value={p.slug}>
                    {p.name}{profilesQuery.data?.profiles.some(other => other.name === p.name && other.slug !== p.slug) ? ` (${p.slug})` : ""}
                  </option>
                ))}
              </select>
              <Link
                href="/profiles"
                className="hidden shrink-0 rounded-lg border border-zinc-800 px-2.5 py-1.5 text-xs text-indigo-300 hover:bg-zinc-900 md:inline-block"
              >
                Manage profiles
              </Link>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-4">

            {opsHealth.data && (
              <Link
                href="/autopilot"
                className="hidden items-center gap-2 rounded-full border border-zinc-800 bg-zinc-900 px-3 py-1 text-xs text-zinc-300 hover:bg-zinc-800 sm:flex"
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    opsHealth.data.autopilot_enabled ? "bg-indigo-400" : "bg-amber-400"
                  }`}
                />
                <span>
                  {opsHealth.data.autopilot_enabled ? "Autopilot active" : "Autopilot paused"}
                </span>
                {opsHealth.data.schema_revision && (
                  <span className="hidden text-zinc-500 xl:inline">· db {opsHealth.data.schema_revision}</span>
                )}
                {(opsHealth.data.active_alert_count ?? 0) > 0 && (
                  <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                    {opsHealth.data.active_alert_count} alert(s)
                  </span>
                )}
              </Link>
            )}

            <div className="flex items-center gap-2 text-xs">
              <span
                className={`h-2 w-2 rounded-full ${
                  connected
                    ? "bg-emerald-400"
                    : health.isPending
                      ? "bg-amber-400"
                      : "bg-red-400"
                }`}
              />

              <span className="sr-only sm:not-sr-only sm:text-zinc-400">
                {status}
              </span>
            </div>

            <CircleUserRound className="hidden h-6 w-6 text-zinc-500 xl:block" />

          </div>
        </header>

        <main key={activeSlug} className="mx-auto max-w-[1600px] p-5 md:p-8">
          {profilesQuery.data && !activeProfile ? (
            <p role="alert">This profile is unavailable. Select another profile to continue.</p>
          ) : children}
        </main>

      </div>
    </div>
  );
}
