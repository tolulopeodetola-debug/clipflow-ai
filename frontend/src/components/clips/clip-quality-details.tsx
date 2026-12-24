"use client";

import { useQuery } from "@tanstack/react-query";

import {
  CheckCircle2,
  AlertTriangle,
  XCircle,
  ShieldCheck,
  Brain,
  Clock,
  Loader2,
  RefreshCw,
} from "lucide-react";

import {
  getClipDetails,
} from "./clip-management-api";

import type {
  QualityCheck,
} from "./clip-management-api";

function formatCheckName(name: string) {
  return name
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) =>
      letter.toUpperCase(),
    );
}

function formatTimestamp(seconds: number) {
  const centiseconds = Math.round(seconds * 100);

  const minutes = Math.floor(
    centiseconds / 6000,
  );

  const remaining = (
    (centiseconds % 6000) / 100
  ).toFixed(2);

  return (
    `${String(minutes).padStart(2, "0")}:` +
    remaining.padStart(5, "0")
  );
}

function QualityCheckRow({
  check,
}: {
  check: QualityCheck;
}) {
  const warning =
    !check.passed &&
    check.severity === "warning";

  const Icon = check.passed
    ? CheckCircle2
    : warning
      ? AlertTriangle
      : XCircle;

  const color = check.passed
    ? "text-emerald-400"
    : warning
      ? "text-amber-400"
      : "text-red-400";

  return (
    <div className="space-y-2 border-b border-zinc-800 py-3 last:border-0">

      <div className="flex items-start gap-3">

        <Icon
          size={17}
          className={`mt-0.5 shrink-0 ${color}`}
        />

        <div className="min-w-0 flex-1">

          <div className="flex flex-wrap items-center justify-between gap-2">

            <p className="text-sm font-medium text-zinc-200">
              {formatCheckName(check.name)}
            </p>

            <span className={`text-xs ${color}`}>
              {check.passed
                ? "Passed"
                : warning
                  ? "Warning"
                  : "Failed"}
            </span>

          </div>

          <p className="mt-1 text-xs leading-relaxed text-zinc-500">
            {check.message}
          </p>

        </div>

      </div>

      {check.details &&
        Object.keys(check.details).length > 0 && (

        <details className="ml-7">

          <summary className="cursor-pointer text-xs text-zinc-500 hover:text-zinc-300">
            Technical details
          </summary>

          <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-zinc-950 p-3 text-xs text-zinc-400">
            {JSON.stringify(
              check.details,
              null,
              2,
            )}
          </pre>

        </details>
      )}

    </div>
  );
}

export function ClipQualityDetails({
  clipId,
}: {
  clipId: string;
}) {
  const query = useQuery({
    queryKey: ["clip-details", clipId],

    queryFn: ({ signal }) =>
      getClipDetails(clipId, signal),

    staleTime: 30_000,
  });

  if (query.isPending) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-zinc-800 p-4 text-sm text-zinc-400">
        <Loader2
          size={16}
          className="animate-spin"
        />
        Loading clip details...
      </div>
    );
  }

  if (query.isError) {
    return (
      <div className="space-y-3 rounded-xl border border-red-500/20 bg-red-500/5 p-4">

        <p
          role="alert"
          className="text-sm text-red-400"
        >
          {query.error.message}
        </p>

        <button
          type="button"
          onClick={() => query.refetch()}
          className="flex items-center gap-2 text-xs text-zinc-300"
        >
          <RefreshCw size={14} />
          Retry
        </button>

      </div>
    );
  }

  const clip = query.data;

  const report = clip.quality_report;

  const candidate = clip.candidate;

  return (
    <div className="space-y-4">

      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">

        <div className="flex items-center gap-2">

          <ShieldCheck
            size={18}
            className="text-indigo-400"
          />

          <h3 className="text-sm font-semibold">
            Quality control
          </h3>

        </div>

        {!report ? (

          <p className="text-sm text-zinc-500">
            No quality report is available.
          </p>

        ) : (

          <>

            <div className="grid grid-cols-3 gap-2">

              <div className="rounded-lg bg-zinc-900 p-3">

                <p className="text-xs text-zinc-500">
                  Passed
                </p>

                <p className="mt-1 text-xl font-semibold text-emerald-400">
                  {report.summary.passed_checks}
                </p>

              </div>

              <div className="rounded-lg bg-zinc-900 p-3">

                <p className="text-xs text-zinc-500">
                  Warnings
                </p>

                <p className="mt-1 text-xl font-semibold text-amber-400">
                  {report.summary.warning_checks}
                </p>

              </div>

              <div className="rounded-lg bg-zinc-900 p-3">

                <p className="text-xs text-zinc-500">
                  Failed
                </p>

                <p className="mt-1 text-xl font-semibold text-red-400">
                  {report.summary.failed_checks}
                </p>

              </div>

            </div>

            <div className="space-y-2">

              <div className="flex justify-between text-xs text-zinc-400">

                <span>
                  Quality checks passed
                </span>

                <span>
                  {report.summary.passed_checks}
                  /
                  {report.summary.total_checks}
                </span>

              </div>

              <div className="h-2 overflow-hidden rounded-full bg-zinc-800">

                <div
                  className="h-full rounded-full bg-emerald-500"
                  style={{
                    width: `${
                      report.summary.total_checks > 0
                        ? Math.min(
                            100,
                            (
                              report.summary.passed_checks /
                              report.summary.total_checks
                            ) * 100,
                          )
                        : 0
                    }%`,
                  }}
                />

              </div>

            </div>

            <details>

              <summary className="cursor-pointer text-sm font-medium text-indigo-400 hover:text-indigo-300">
                View all {report.summary.total_checks} quality checks
              </summary>

              <div className="mt-2">

                {report.checks.map((check, index) => (
                  <QualityCheckRow
                    key={`${check.name}-${index}`}
                    check={check}
                  />
                ))}

              </div>

            </details>

          </>

        )}

      </section>

      {candidate && (

        <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">

          <div className="flex items-center gap-2">

            <Brain
              size={18}
              className="text-indigo-400"
            />

            <h3 className="text-sm font-semibold">
              AI selection reasoning
            </h3>

          </div>

          <div className="grid grid-cols-2 gap-3">

            <div className="rounded-lg bg-zinc-900 p-3">

              <p className="text-xs text-zinc-500">
                Engagement score
              </p>

              <p className="mt-1 text-2xl font-semibold text-indigo-400">
                {candidate.engagement_score}
                <span className="text-xs text-zinc-500">
                  /100
                </span>
              </p>

            </div>

            <div className="rounded-lg bg-zinc-900 p-3">

              <p className="text-xs text-zinc-500">
                Duration profile
              </p>

              <p className="mt-2 text-sm font-medium text-zinc-200">
                {candidate.duration_profile ??
                  "Unspecified"}
              </p>

            </div>

          </div>

          <p className="text-xs text-zinc-500">
            AI-estimated engagement potential,
            not actual social media performance.
          </p>

          <div className="space-y-3 rounded-lg bg-zinc-950/50 p-3">

            <div className="flex items-center gap-2 text-xs text-zinc-400">

              <Clock size={14} />

              Source video timestamps

            </div>

            <div className="flex items-center justify-between gap-3">

              <span className="text-sm font-medium">
                {formatTimestamp(
                  candidate.start_seconds,
                )}
              </span>

              <div className="h-1 flex-1 rounded-full bg-indigo-500" />

              <span className="text-sm font-medium">
                {formatTimestamp(
                  candidate.end_seconds,
                )}
              </span>

            </div>

            <p className="text-center text-xs text-zinc-500">
              {candidate.duration_seconds.toFixed(2)}
              {" "}seconds selected
            </p>

          </div>

          <div className="space-y-2">

            <p className="text-xs font-medium text-zinc-400">
              Why this moment was selected
            </p>

            <p className="text-sm leading-relaxed text-zinc-300">
              {candidate.reason ??
                "No selection reasoning available."}
            </p>

          </div>

          <details className="border-t border-zinc-800 pt-3">

            <summary className="cursor-pointer text-xs font-medium text-indigo-400">
              Original AI-generated content
            </summary>

            <div className="mt-3 space-y-4">

              {[
                {
                  label: "Original title",
                  value: candidate.title,
                },
                {
                  label: "Original hook",
                  value: candidate.hook,
                },
                {
                  label: "Original summary",
                  value: candidate.summary,
                },
              ].map((item) => (

                <div
                  key={item.label}
                  className="space-y-1"
                >

                  <p className="text-xs text-zinc-500">
                    {item.label}
                  </p>

                  <p className="text-sm leading-relaxed text-zinc-300">
                    {item.value ?? "Unavailable"}
                  </p>

                </div>

              ))}

            </div>

          </details>

        </section>

      )}

    </div>
  );
}
