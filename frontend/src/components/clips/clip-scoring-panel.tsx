"use client";

import { useState } from "react";

import {
  AlertCircle,
  BarChart3,
  Loader2,
  RefreshCw,
} from "lucide-react";

import { useClipScoring } from "./use-clip-scoring";

import {
  SCORING_DIMENSIONS,
  SCORING_DIMENSION_LABELS,
  SCORING_ELIGIBILITY_LABELS,
  type ClipScoringAssessment,
  type ScoringDimension,
  type ScoringStage,
} from "./clip-scoring-types";


const panelClass =
  "space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/50 p-4";


function formatNumber(value: number | null) {
  if (value === null) {
    return "N/A";
  }

  return Number.isInteger(value)
    ? String(value)
    : value.toFixed(1);
}


function formatStatus(value: string) {
  return value
    .replaceAll("_", " ")
    .replace(/^./, (letter) =>
      letter.toUpperCase(),
    );
}


function formatBlocker(blocker: string) {
  const prefix = "dimension_below_threshold:";

  if (blocker.startsWith(prefix)) {
    const dimension = blocker.slice(
      prefix.length,
    ) as ScoringDimension;

    const label =
      SCORING_DIMENSION_LABELS[dimension] ??
      formatStatus(dimension);

    return `${label} is below the required threshold.`;
  }

  switch (blocker) {
    case "quality_control_failed":
      return "Technical quality control failed.";

    case "overall_score_below_threshold":
      return "Overall score is below the required threshold.";

    case "confidence_below_threshold":
      return "Confidence is below the required threshold.";

    default:
      return "An additional scoring requirement has not been met.";
  }
}


function eligibilityColor(
  status: ClipScoringAssessment["eligibility_status"],
) {
  switch (status) {
    case "eligible":
      return "bg-emerald-500/10 text-emerald-400";

    case "blocked":
      return "bg-red-500/10 text-red-400";

    case "insufficient_evidence":
      return "bg-amber-500/10 text-amber-400";

    default:
      return "bg-zinc-800 text-zinc-400";
  }
}


function DimensionRow({
  name,
  assessment,
}: {
  name: ScoringDimension;
  assessment: ClipScoringAssessment;
}) {
  const dimension = assessment.dimensions[name];

  const missing =
    dimension.status === "missing_evidence" ||
    dimension.score === null;

  const meetsThreshold =
    dimension.status === "meets_threshold";

  const textColor = missing
    ? "text-zinc-500"
    : meetsThreshold
      ? "text-emerald-400"
      : "text-red-400";

  const barColor = meetsThreshold
    ? "bg-emerald-500"
    : "bg-red-500";

  return (
    <div className="space-y-1.5">

      <div className="flex items-center justify-between gap-2 text-xs">

        <span className="font-medium text-zinc-200">
          {SCORING_DIMENSION_LABELS[name]}
        </span>

        <span className={textColor}>
          {missing
            ? "Missing evidence"
            : `${formatNumber(dimension.score)}/100`}
        </span>

      </div>

      <div
        className="relative h-2 rounded-full bg-zinc-800"
        aria-label={
          missing
            ? `${SCORING_DIMENSION_LABELS[name]}: missing evidence`
            : `${SCORING_DIMENSION_LABELS[name]}: ${dimension.score} out of 100`
        }
      >

        {!missing && (
          <div
            className={`h-full rounded-full ${barColor}`}
            style={{
              width: `${Math.max(
                0,
                Math.min(
                  100,
                  dimension.score ?? 0,
                ),
              )}%`,
            }}
          />
        )}

        <div
          className="absolute inset-y-0 w-0.5 bg-zinc-300"
          style={{
            left: `${dimension.threshold}%`,
          }}
          title={`Required: ${dimension.threshold}`}
        />

      </div>

      <div className="flex justify-between text-[11px] text-zinc-500">

        <span>
          Weight: {formatNumber(dimension.weight)}%
        </span>

        <span>
          Required: {formatNumber(dimension.threshold)}
        </span>

      </div>

    </div>
  );
}


function Metric({
  label,
  value,
  detail,
}: {
  label: string;
  value: string;
  detail: string;
}) {
  return (
    <div className="min-w-0 rounded-lg border border-zinc-800 bg-zinc-950/50 p-3">

      <p className="text-xs text-zinc-500">
        {label}
      </p>

      <p className="mt-1 text-xl font-semibold text-zinc-100">
        {value}
      </p>

      <p className="mt-1 text-[11px] text-zinc-500">
        {detail}
      </p>

    </div>
  );
}


function AssessmentDetails({
  assessment,
}: {
  assessment: ClipScoringAssessment;
}) {
  return (
    <div className="space-y-4">

      <div className="flex flex-wrap items-center justify-between gap-2">

        <span className="text-xs text-zinc-400">
          {assessment.scoring_stage === "final"
            ? "Rendered clip assessment"
            : "Pre-render assessment"}
        </span>

        <span
          className={`rounded-full px-2.5 py-1 text-xs ${eligibilityColor(
            assessment.eligibility_status,
          )}`}
        >
          {
            SCORING_ELIGIBILITY_LABELS[
              assessment.eligibility_status
            ]
          }
        </span>

      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">

        <Metric
          label="Overall score"
          value={formatNumber(
            assessment.overall_score,
          )}
          detail={`Target: ${assessment.policy.minimum_overall_score}`}
        />

        <Metric
          label="Confidence"
          value={formatNumber(
            assessment.confidence_score,
          )}
          detail={`Target: ${assessment.policy.minimum_confidence}`}
        />

        <Metric
          label="Evidence coverage"
          value={`${formatNumber(
            assessment.evidence_coverage,
          )}%`}
          detail={`${assessment.available_dimensions.length} of 8 dimensions`}
        />

      </div>

      {assessment.missing_dimensions.length > 0 && (
        <div className="rounded-lg border border-amber-500/20 bg-amber-500/5 p-3 text-xs text-amber-300">

          <p className="font-medium">
            Incomplete scoring evidence
          </p>

          <p className="mt-1 leading-relaxed">
            Missing evidence is not treated as zero.
            Overall score and confidence may remain
            unavailable until the required evidence
            is present.
          </p>

        </div>
      )}

      <div className="space-y-4 border-t border-zinc-800 pt-4">

        {SCORING_DIMENSIONS.map((name) => (
          <DimensionRow
            key={name}
            name={name}
            assessment={assessment}
          />
        ))}

      </div>

      {assessment.blockers.length > 0 && (
        <div className="space-y-2 border-t border-zinc-800 pt-4">

          <h4 className="text-xs font-semibold text-zinc-200">
            Eligibility blockers
          </h4>

          {assessment.blockers.map(
            (blocker, index) => (
              <div
                key={`${blocker}-${index}`}
                className="flex items-start gap-2 text-xs text-red-300"
              >

                <AlertCircle
                  size={14}
                  className="mt-0.5 shrink-0"
                />

                <span>
                  {formatBlocker(blocker)}
                </span>

              </div>
            ),
          )}

        </div>
      )}

      <div className="space-y-1 border-t border-zinc-800 pt-3 text-[11px] text-zinc-500">

        <p>
          Policy: {assessment.policy.name}
          {" · "}
          Version {assessment.policy.version}
        </p>

        <p>
          Model: {assessment.model_name ?? "Unavailable"}
        </p>

        <p>
          Scoring engine: {assessment.scoring_engine_version}
        </p>

      </div>

    </div>
  );
}


export function ClipScoringPanel({
  clipId,
}: {
  clipId: string;
}) {
  const query = useClipScoring(clipId);

  const [preferredStage, setPreferredStage] =
    useState<ScoringStage>("final");

  const result = query.data;

  const assessment = result
    ? preferredStage === "preliminary"
      ? result.preliminary ?? result.final
      : result.final ?? result.preliminary
    : null;

  const activeStage =
    assessment?.scoring_stage ?? preferredStage;

  const notScored =
    result?.scoring_status === "not_scored";

  return (
    <section
      className={panelClass}
      aria-label="AI scoring assessment"
    >

      <div className="flex items-center justify-between gap-3">

        <div className="flex items-center gap-2">

          <BarChart3
            size={17}
            className="text-indigo-400"
          />

          <h3 className="text-sm font-semibold">
            AI Scoring Assessment
          </h3>

        </div>

        <button
          type="button"
          onClick={() => {
            void query.refetch();
          }}
          disabled={query.isFetching}
          aria-label="Refresh scoring assessment"
          title="Refresh scoring assessment"
          className="rounded-md p-1.5 text-zinc-400 hover:bg-zinc-800 disabled:opacity-40"
        >

          <RefreshCw
            size={15}
            className={
              query.isFetching
                ? "animate-spin"
                : ""
            }
          />

        </button>

      </div>

      {query.isPending ? (

        <div
          role="status"
          className="flex items-center gap-2 py-4 text-xs text-zinc-400"
        >

          <Loader2
            size={16}
            className="animate-spin"
          />

          Loading scoring assessment...

        </div>

      ) : query.isError ? (

        <div
          role="alert"
          className="space-y-2 rounded-lg border border-red-500/20 bg-red-500/5 p-3"
        >

          <p className="text-xs font-medium text-red-300">
            Scoring assessment unavailable
          </p>

          <p className="text-xs text-zinc-400">
            The assessment could not be retrieved.
            Existing clip functionality remains
            available.
          </p>

          <button
            type="button"
            disabled={query.isFetching}
            onClick={() => {
              void query.refetch();
            }}
            className="text-xs font-medium text-indigo-400 hover:text-indigo-300 disabled:opacity-40"
          >
            Try again
          </button>

        </div>

      ) : notScored ? (

        <div className="space-y-2 rounded-lg bg-zinc-950/60 p-3">

          <p className="text-xs font-medium text-zinc-300">
            No AI assessment available
          </p>

          <p className="text-xs leading-relaxed text-zinc-500">
            This clip does not have a persisted
            scoring assessment. Existing playback,
            review and delivery functionality
            remains available.
          </p>

        </div>

      ) : assessment ? (

        <>

          <div
            className="grid grid-cols-2 gap-1 rounded-lg bg-zinc-950 p-1"
            role="group"
            aria-label="Scoring assessment stage"
          >

            {(
              ["preliminary", "final"] as const
            ).map((stage) => {

              const available = Boolean(
                result?.[stage],
              );

              const selected =
                activeStage === stage;

              return (
                <button
                  key={stage}
                  type="button"
                  disabled={!available}
                  aria-pressed={selected}
                  onClick={() =>
                    setPreferredStage(stage)
                  }
                  className={`rounded-md px-2 py-2 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-30 ${
                    selected
                      ? "bg-indigo-500/15 font-medium text-indigo-300"
                      : "text-zinc-400 hover:bg-zinc-800"
                  }`}
                >
                  {stage === "preliminary"
                    ? "Preliminary"
                    : "Final assessment"}
                </button>
              );
            })}

          </div>

          <AssessmentDetails
            assessment={assessment}
          />

          {result && (
            <div className="space-y-2 border-t border-zinc-800 pt-3 text-xs">

              <div className="flex justify-between gap-2">

                <span className="text-zinc-500">
                  Technical quality
                </span>

                <span className="text-zinc-200">
                  {formatStatus(
                    result.quality_status,
                  )}
                </span>

              </div>

              <div className="flex justify-between gap-2">

                <span className="text-zinc-500">
                  Human review
                </span>

                <span className="text-zinc-200">
                  {formatStatus(
                    result.review_status,
                  )}
                </span>

              </div>

              <p className="leading-relaxed text-zinc-500">
                Scoring eligibility is separate
                from human approval and platform
                publishing readiness.
              </p>

            </div>
          )}

        </>

      ) : (

        <p className="text-xs text-zinc-500">
          No assessment details are available.
        </p>

      )}

    </section>
  );
}
