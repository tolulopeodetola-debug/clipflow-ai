"use client";

import {
  Menu,
  CircleUserRound,
} from "lucide-react";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";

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

        <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-zinc-800 bg-[#101014]/95 px-5 backdrop-blur">

          <div className="flex items-center gap-3">
            <button
              type="button"
              aria-label="Open navigation"
              onClick={() => setMobileOpen(true)}
              className="rounded-lg p-2 hover:bg-zinc-800 lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>

            <span className="text-sm text-zinc-400">
              Default Workspace
            </span>
          </div>

          <div className="flex items-center gap-4">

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
                  <span className="text-zinc-500">· db {opsHealth.data.schema_revision}</span>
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

              <span className="text-zinc-400">
                {status}
              </span>
            </div>

            <CircleUserRound className="h-6 w-6 text-zinc-500" />

          </div>
        </header>

        <main className="mx-auto max-w-[1600px] p-5 md:p-8">
          {children}
        </main>

      </div>
    </div>
  );
}
