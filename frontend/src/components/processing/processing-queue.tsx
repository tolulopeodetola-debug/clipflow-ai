"use client";

import { WorkerManager } from "./worker-manager";
import { useState } from "react";

import Link from "next/link";

import {
  RefreshCw,
  Clock,
  Activity,
  CheckCircle2,
  AlertCircle,
  RotateCcw,
} from "lucide-react";

import {
  useJobs,
  useVideos,
} from "@/hooks/use-dashboard";

import {
  useRetryJob,
} from "@/hooks/use-production";

import {
  formatStatus,
  formatDuration,
} from "@/utils/format";

import type {
  ProcessingJob,
} from "@/types/api";

function JobCard({
  job,
  filename,
}: {
  job: ProcessingJob;
  filename: string;
}) {
  const retry = useRetryJob();

  const completed = job.status === "completed";

  const failed =
    job.status === "failed" ||
    job.status === "interrupted";

  const running = job.status === "running";

  const progress = Math.max(
    0,
    Math.min(100, job.progress)
  );

  const elapsed =
    job.started_at && job.finished_at
      ? Math.max(
          0,
          (
            new Date(job.finished_at).getTime() -
            new Date(job.started_at).getTime()
          ) / 1000
        )
      : null;

  return (
    <article className="rounded-xl border border-zinc-800 bg-zinc-900 p-5">

      <div className="flex flex-wrap items-start justify-between gap-4">

        <div className="min-w-0 flex-1">
          <h3 className="break-all font-medium">
            {filename}
          </h3>

          <p className="mt-1 text-xs text-zinc-500">
            Job {job.job_id.slice(0, 8)}
            {" · "}
            Attempt {job.attempt_count}
            {" · "}
            Up to {job.max_clips} clips
          </p>
        </div>

        <span
          className={`rounded-full px-3 py-1 text-xs ${
            completed
              ? "bg-emerald-500/10 text-emerald-400"
              : failed
                ? "bg-red-500/10 text-red-400"
                : running
                  ? "bg-indigo-500/10 text-indigo-400"
                  : "bg-amber-500/10 text-amber-400"
          }`}
        >
          {formatStatus(job.status)}
        </span>

      </div>

      <div className="mt-6">

        <div className="mb-2 flex justify-between gap-4 text-sm">
          <span className="text-zinc-400">
            {formatStatus(job.current_stage)}
          </span>

          <span className="font-medium">
            {progress}%
          </span>
        </div>

        <div
          role="progressbar"
          aria-label="Processing progress"
          aria-valuenow={progress}
          aria-valuemin={0}
          aria-valuemax={100}
          className="h-2 overflow-hidden rounded-full bg-zinc-800"
        >
          <div
            className={`h-full rounded-full transition-all ${
              completed
                ? "bg-emerald-500"
                : failed
                  ? "bg-red-500"
                  : "bg-indigo-500"
            }`}
            style={{
              width: `${progress}%`,
            }}
          />
        </div>

      </div>

      <div className="mt-4 flex flex-wrap gap-4 text-xs text-zinc-500">

        <span>
          Language: {job.language ?? "Auto-detect"}
        </span>

        <span>
          Created: {new Date(job.created_at).toLocaleString()}
        </span>

        {elapsed !== null &&
          Number.isFinite(elapsed) && (
            <span>
              Duration: {formatDuration(elapsed)}
            </span>
          )}

      </div>

      {failed && (
        <div className="mt-4 rounded-lg border border-red-500/20 bg-red-500/5 p-4">

          <p className="text-sm text-red-400">
            {job.error_message ?? "Processing failed."}
          </p>

          {retry.isError && (
            <p className="mt-2 text-sm text-red-400">
              {retry.error.message}
            </p>
          )}

          <button
            type="button"
            disabled={retry.isPending}
            onClick={() => retry.mutate(job.job_id)}
            className="mt-3 flex items-center gap-2 rounded-lg border border-zinc-700 px-3 py-2 text-sm disabled:opacity-50"
          >
            <RotateCcw className="h-4 w-4" />

            {retry.isPending
              ? "Retrying..."
              : "Retry processing"}
          </button>

        </div>
      )}

      {completed && (
        <p className="mt-4 flex items-center gap-2 text-xs text-emerald-400">
          <CheckCircle2 className="h-4 w-4" />
          Processing completed. Check the overview for generated clips.
        </p>
      )}

    </article>
  );
}

export function ProcessingQueue() {
  const jobs = useJobs();
  const videos = useVideos();

  const [filter, setFilter] = useState("all");

  const records = jobs.data?.jobs ?? [];

  const counts = [
    {
      label: "Queued",
      icon: Clock,
      value: records.filter(
        (job) => job.status === "queued"
      ).length,
    },
    {
      label: "Running",
      icon: Activity,
      value: records.filter(
        (job) => job.status === "running"
      ).length,
    },
    {
      label: "Completed",
      icon: CheckCircle2,
      value: records.filter(
        (job) => job.status === "completed"
      ).length,
    },
    {
      label: "Failed",
      icon: AlertCircle,
      value: records.filter(
        (job) =>
          job.status === "failed" ||
          job.status === "interrupted"
      ).length,
    },
  ];

  const filenames = new Map(
    (videos.data?.videos ?? []).map(
      (video) => [
        video.video_id,
        video.original_filename,
      ]
    )
  );

  const filtered = records.filter(
    (job) =>
      filter === "all" ||
      job.status === filter
  );

  return (
    <div className="space-y-7">

      <div className="flex flex-wrap items-center justify-between gap-4">

        <div>
          <h1 className="text-3xl font-bold">
            Processing queue
          </h1>

          <p className="mt-2 text-sm text-zinc-400">
            Monitor background AI production jobs.
          </p>
        </div>

        <div className="flex gap-3">

          <button
            type="button"
            onClick={() => void jobs.refetch()}
            className="flex items-center gap-2 rounded-lg border border-zinc-700 px-4 py-2 text-sm"
          >
            <RefreshCw
              className={`h-4 w-4 ${
                jobs.isFetching ? "animate-spin" : ""
              }`}
            />
            Refresh
          </button>

          <Link
            href="/sources"
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium"
          >
            New processing job
          </Link>

        </div>
      </div>

      <WorkerManager queued={counts[0].value}/>
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">

        {counts.map((item) => {
          const Icon = item.icon;

          return (
            <div
              key={item.label}
              className="rounded-xl border border-zinc-800 bg-zinc-900 p-5"
            >
              <div className="flex items-center justify-between">
                <p className="text-sm text-zinc-400">
                  {item.label}
                </p>

                <Icon className="h-5 w-5 text-indigo-400" />
              </div>

              <p className="mt-4 text-3xl font-bold">
                {jobs.isPending || jobs.isError
                  ? "—"
                  : item.value}
              </p>
            </div>
          );
        })}

      </div>

      <div className="flex flex-wrap items-center justify-between gap-4">

        <select
          aria-label="Filter processing jobs"
          value={filter}
          onChange={(event) =>
            setFilter(event.target.value)
          }
          className="rounded-lg border border-zinc-700 bg-zinc-900 px-4 py-2 text-sm"
        >
          <option value="all">All jobs</option>
          <option value="queued">Queued</option>
          <option value="running">Running</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed</option>
          <option value="interrupted">Interrupted</option>
        </select>

        <p className="text-xs text-zinc-500">
          Automatically refreshed every 5 seconds
        </p>

      </div>

      {jobs.isPending && (
        <p className="text-sm text-zinc-400">
          Loading processing jobs...
        </p>
      )}

      {jobs.isError && (
        <p className="text-sm text-red-400">
          {jobs.error.message}
        </p>
      )}

      {!jobs.isPending &&
        !jobs.isError &&
        filtered.length === 0 && (
          <div className="rounded-xl border border-zinc-800 bg-zinc-900 p-10 text-center text-sm text-zinc-500">
            No matching processing jobs.
          </div>
        )}

      <div className="space-y-4">
        {filtered.filter(job=>job.status!=="completed").map((job) => (
          <JobCard
            key={job.job_id}
            job={job}
            filename={
              filenames.get(job.video_id) ??
              job.video_id
            }
          />
        ))}
        {filtered.some(job=>job.status==="completed") &&
          <details key={filter} open={filter==="completed"} className="space-y-3 rounded-xl border border-white/10 p-4">
            <summary className="cursor-pointer text-sm text-zinc-300">Completed jobs · {counts[2].value}</summary>
            {filtered.filter(job=>job.status==="completed").map(job=>
              <JobCard key={job.job_id} job={job} filename={filenames.get(job.video_id) ?? job.video_id}/>)}
          </details>}
      </div>

    </div>
  );
}
