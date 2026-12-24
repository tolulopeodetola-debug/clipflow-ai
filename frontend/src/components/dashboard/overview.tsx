"use client";

import {
  Video,
  Sparkles,
  Scissors,
  Clock,
  RefreshCw,
  AlertCircle,
  CheckCircle2,
  HardDrive,
  Film,
  Play,
} from "lucide-react";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import {
  useClipStats,
  useVideos,
  useJobs,
  useRecentClips,
} from "@/hooks/use-dashboard";

import {
  formatDuration,
  formatBytes,
  formatStatus,
} from "@/utils/format";

export function Overview() {
  const stats = useClipStats();
  const videos = useVideos();
  const jobs = useJobs();
  const recent = useRecentClips();
  const queryClient = useQueryClient();
  const opsHealth = useQuery({
    queryKey: ["ops-health"],
    queryFn: ({ signal }) =>
      apiRequest<{
        workers?: {
          worker_name: string;
          status: string;
          last_seen_at: string | null;
          items_processed: number;
          last_error: string | null;
        }[];
        active_alerts?: {
          id: string;
          severity: string;
          category: string;
          message: string;
          created_at: string;
        }[];
      }>("/operations/health", { signal }),
    refetchInterval: 30000,
  });
  const ackAlert = useMutation({
    mutationFn: (id: string) =>
      apiRequest(`/operations/alerts/${id}/acknowledge`, { method: "POST" }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["ops-health"] }),
  });

  const queries = [stats, videos, jobs, recent];

  const loading = queries.some(
    (query) => query.isPending
  );

  const failed = queries.some(
    (query) => query.isError
  );

  const refreshing = queries.some(
    (query) => query.isFetching
  );

  const refresh = () => {
    queries.forEach((query) => {
      void query.refetch();
    });
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <div className="h-10 w-56 animate-pulse rounded-lg bg-zinc-800" />

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {[1, 2, 3, 4].map((item) => (
            <div
              key={item}
              className="h-36 animate-pulse rounded-xl bg-zinc-900"
            />
          ))}
        </div>

        <div className="h-64 animate-pulse rounded-xl bg-zinc-900" />
      </div>
    );
  }

  if (
    failed ||
    !stats.data ||
    !videos.data ||
    !jobs.data ||
    !recent.data
  ) {
    return (
      <div className="rounded-xl border border-red-500/20 bg-red-500/5 p-8">
        <AlertCircle className="mb-4 h-8 w-8 text-red-400" />

        <h2 className="text-xl font-semibold">
          Unable to load dashboard
        </h2>

        <p className="mt-2 text-sm text-zinc-400">
          Check that the FastAPI backend is running.
        </p>

        {queries
          .filter((query) => query.isError)
          .map((query, index) => (
            <p
              key={index}
              className="mt-2 text-sm text-red-400"
            >
              {query.error?.message}
            </p>
          ))}

        <button
          onClick={refresh}
          className="mt-5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white"
        >
          Try again
        </button>
      </div>
    );
  }

  const data = stats.data;

  const metrics = [
    {
      title: "Source videos",
      value: videos.data.count,
      icon: Video,
      description: "Available source content",
    },
    {
      title: "AI moments",
      value: data.total_candidates,
      icon: Sparkles,
      description: "Detected content opportunities",
    },
    {
      title: "Generated clips",
      value: data.total_clips,
      icon: Scissors,
      description: "Rendered short-form videos",
    },
    {
      title: "Pending review",
      value: data.review_status.pending_review,
      icon: Clock,
      description: "Awaiting human approval",
    },
  ];

  const pipeline = [
    {
      title: "Detected candidates",
      count: data.total_candidates,
    },
    {
      title: "Rendered candidates",
      count: data.rendered_candidates,
    },
    {
      title: "Pending review",
      count: data.review_status.pending_review,
    },
    {
      title: "Approved clips",
      count: data.review_status.approved,
    },
  ];

  const maximum = Math.max(
    1,
    ...pipeline.map((item) => item.count)
  );

  const jobCounts = {
    queued: jobs.data.jobs.filter(
      (job) => job.status === "queued"
    ).length,

    running: jobs.data.jobs.filter(
      (job) => job.status === "running"
    ).length,

    completed: jobs.data.jobs.filter(
      (job) => job.status === "completed"
    ).length,

    failed: jobs.data.jobs.filter(
      (job) =>
        job.status === "failed" ||
        job.status === "interrupted"
    ).length,
  };

  return (
    <div className="space-y-7">

      <div className="flex flex-wrap items-center justify-between gap-4">

        <div>
          <h1 className="text-3xl font-bold tracking-tight">
            Overview
          </h1>

          <p className="mt-2 text-sm text-zinc-400">
            Monitor your AI content production pipeline.
          </p>
        </div>

        <button
          onClick={refresh}
          disabled={refreshing}
          className="flex items-center gap-2 rounded-lg border border-zinc-700 bg-zinc-900 px-4 py-2 text-sm hover:bg-zinc-800 disabled:opacity-50"
        >
          <RefreshCw
            className={`h-4 w-4 ${
              refreshing ? "animate-spin" : ""
            }`}
          />

          Refresh
        </button>

      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">

        {metrics.map((metric) => {
          const Icon = metric.icon;

          return (
            <div
              key={metric.title}
              className="rounded-xl border border-zinc-800 bg-zinc-900 p-5"
            >
              <div className="flex items-center justify-between">
                <p className="text-sm text-zinc-400">
                  {metric.title}
                </p>

                <Icon className="h-5 w-5 text-indigo-400" />
              </div>

              <p className="mt-4 text-4xl font-bold tabular-nums">
                {metric.value}
              </p>

              <p className="mt-2 text-xs text-zinc-500">
                {metric.description}
              </p>
            </div>
          );
        })}

      </div>

      <div className="grid gap-5 xl:grid-cols-2">

        <section className="rounded-xl border border-zinc-800 bg-zinc-900 p-6">

          <h2 className="text-lg font-semibold">
            Content pipeline
          </h2>

          <p className="mt-1 text-xs text-zinc-500">
            Current library distribution
          </p>

          <div className="mt-6 space-y-5">

            {pipeline.map((item) => (
              <div key={item.title}>

                <div className="mb-2 flex justify-between text-sm">
                  <span className="text-zinc-400">
                    {item.title}
                  </span>

                  <span className="font-medium">
                    {item.count}
                  </span>
                </div>

                <div className="h-2 overflow-hidden rounded-full bg-zinc-800">
                  <div
                    className="h-full rounded-full bg-indigo-500 transition-all"
                    style={{
                      width: `${item.count / maximum * 100}%`,
                    }}
                  />
                </div>

              </div>
            ))}

          </div>
        </section>

        <section className="rounded-xl border border-zinc-800 bg-zinc-900 p-6">

          <h2 className="text-lg font-semibold">
            Processing activity
          </h2>

          <p className="mt-1 text-xs text-zinc-500">
            Automatically refreshed every five seconds
          </p>

          <div className="mt-6 grid grid-cols-2 gap-3">

            {Object.entries(jobCounts).map(
              ([status, count]) => (
                <div
                  key={status}
                  className="rounded-lg border border-zinc-800 bg-zinc-950 p-4"
                >
                  <p className="text-xs capitalize text-zinc-400">
                    {status}
                  </p>

                  <p className="mt-2 text-3xl font-semibold">
                    {count}
                  </p>
                </div>
              )
            )}

          </div>
        </section>

      </div>

      <div className="grid gap-4 md:grid-cols-3">

        <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-5">
          <CheckCircle2 className="mb-3 h-5 w-5 text-emerald-400" />

          <p className="text-xs text-zinc-400">
            Quality checks passed
          </p>

          <p className="mt-2 text-2xl font-bold">
            {data.quality_status.passed}/{data.total_clips}
          </p>
        </div>

        <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-5">
          <Film className="mb-3 h-5 w-5 text-indigo-400" />

          <p className="text-xs text-zinc-400">
            Generated content duration
          </p>

          <p className="mt-2 text-2xl font-bold">
            {formatDuration(data.total_duration_seconds)}
          </p>
        </div>

        <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-5">
          <HardDrive className="mb-3 h-5 w-5 text-indigo-400" />

          <p className="text-xs text-zinc-400">
            Generated clip storage
          </p>

          <p className="mt-2 text-2xl font-bold">
            {formatBytes(data.total_file_size_bytes)}
          </p>
        </div>

      </div>

      {opsHealth.data && (
        <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-lg font-semibold">Worker heartbeats & operational alerts</h2>
              <p className="mt-1 text-xs text-zinc-500">
                Run `python -m app.workers.supervisor` for unified supervised execution
              </p>
            </div>
            <span className="text-xs text-zinc-400">
              {opsHealth.data.active_alerts?.length ?? 0} active alert(s)
            </span>
          </div>
          {opsHealth.data.workers && opsHealth.data.workers.length > 0 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              {opsHealth.data.workers.map((w) => (
                <div key={w.worker_name} className="rounded-lg border border-zinc-800 bg-zinc-950 p-3 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium capitalize text-zinc-200">{w.worker_name}</span>
                    <span className={`rounded px-1.5 py-0.5 text-[10px] ${
                      w.status === "healthy"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : w.status === "not_started"
                          ? "bg-zinc-800 text-zinc-400"
                          : "bg-amber-500/20 text-amber-300"
                    }`}>
                      {formatStatus(w.status)}
                    </span>
                  </div>
                  <p className="mt-2 text-zinc-500">
                    {w.last_seen_at ? `Seen ${new Date(w.last_seen_at).toLocaleTimeString()}` : "Never started"}
                  </p>
                  {w.last_error && <p className="mt-1 truncate text-red-400" title={w.last_error}>{w.last_error}</p>}
                </div>
              ))}
            </div>
          )}
          {opsHealth.data.active_alerts && opsHealth.data.active_alerts.length > 0 && (
            <div className="space-y-2 pt-2">
              {opsHealth.data.active_alerts.map((alert) => (
                <div key={alert.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-800/50 bg-amber-950/20 px-4 py-2.5 text-xs">
                  <div>
                    <span className="font-semibold uppercase text-amber-300">{alert.severity}</span>
                    <span className="mx-2 text-zinc-500">·</span>
                    <span className="text-zinc-200">{alert.message}</span>
                  </div>
                  <button
                    disabled={ackAlert.isPending}
                    onClick={() => ackAlert.mutate(alert.id)}
                    className="rounded border border-zinc-700 px-2.5 py-1 text-zinc-300 hover:bg-zinc-800"
                  >
                    Acknowledge
                  </button>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      <section className="rounded-xl border border-zinc-800 bg-zinc-900">

        <div className="border-b border-zinc-800 p-6">
          <h2 className="text-lg font-semibold">
            Recent clips
          </h2>

          <p className="mt-1 text-xs text-zinc-500">
            Latest generated content
          </p>
        </div>

        {recent.data.clips.length === 0 ? (
          <p className="p-8 text-center text-sm text-zinc-500">
            No clips have been generated yet.
          </p>
        ) : (
          <div className="divide-y divide-zinc-800">

            {recent.data.clips.map((clip) => (
              <div
                key={clip.clip_id}
                className="flex flex-wrap items-center gap-4 p-5"
              >

                <div className="flex h-14 w-10 shrink-0 items-center justify-center rounded-md bg-zinc-800">
                  <Play className="h-4 w-4 text-zinc-400" />
                </div>

                <div className="min-w-[140px] flex-1">

                  <p className="text-sm font-medium">
                    {clip.title}
                  </p>

                  <p className="mt-1 text-xs text-zinc-500">
                    {formatDuration(clip.duration_seconds)}
                    {" · "}
                    Score {clip.engagement_score}
                  </p>

                </div>

                <span className="rounded-full border border-zinc-700 px-3 py-1 text-xs text-zinc-300">
                  {formatStatus(clip.review_status)}
                </span>

              </div>
            ))}

          </div>
        )}

      </section>

      <p className="text-center text-xs text-zinc-600">
        Live workspace data · ClipFlow AI V1
      </p>

    </div>
  );
}
