"use client";

import Link from "next/link";
import { handoffMessage } from "@/utils/format";
import { canDownload } from "./download-policy";
import { useQuery } from "@tanstack/react-query";

import {
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Download,
  Lock,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";

import type { Clip } from "./clip-api";

import {
  getPublishingReadiness,
  getClipDownloadUrl,
  type PublishingReadiness,
} from "./clip-delivery-api";

interface ClipDeliveryPanelProps {
  clip: Clip;
}

const CHECK_LABELS: Record<
  keyof PublishingReadiness["checks"],
  string
> = {
  processing_completed: "Processing completed",
  quality_accepted: "Technical quality accepted",
  approved: "Clip approved",
  valid_title: "Valid title",
  media_available: "Video file available",
  media_size_valid: "Video file size verified",
};

function formatLabel(value: string): string {
  return value
    .replaceAll("_", " ")
    .replace(/^./, (character) =>
      character.toUpperCase(),
    );
}

function formatFileSize(bytes: number): string {
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

export function ClipDeliveryPanel({
  clip,
}: ClipDeliveryPanelProps) {

  const readinessQuery = useQuery({
    queryKey: [
      "clip-readiness",
      clip.clip_id,
      clip.review_status,
      clip.updated_at,
    ],

    queryFn: ({ signal }) =>
      getPublishingReadiness(
        clip.clip_id,
        signal,
      ),

    staleTime: 0,
    refetchInterval: 10000,
  });

  const readiness = readinessQuery.data;

  const downloadAllowed = readiness?.export_ready === true && canDownload(clip, readiness, readinessQuery.isError);

  return (
    <section
      className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-950/50 p-4"
    >

      <div className="flex items-center justify-between gap-3">

        <div className="flex items-center gap-2">
          <ShieldCheck
            size={18}
            className="text-indigo-400"
          />

          <h3 className="text-sm font-semibold">
            Content readiness
          </h3>
        </div>

        <button
          type="button"
          aria-label="Refresh publishing readiness"
          disabled={readinessQuery.isFetching}
          onClick={() => {
            void readinessQuery.refetch();
          }}
          className="text-zinc-400 hover:text-white disabled:opacity-40"
        >
          <RefreshCw
            size={15}
            className={
              readinessQuery.isFetching
                ? "animate-spin"
                : ""
            }
          />
        </button>

      </div>

      {readinessQuery.isPending ? (

        <div className="flex items-center gap-2 text-sm text-zinc-400">

          <Loader2
            size={16}
            className="animate-spin"
          />

          Checking content readiness...

        </div>

      ) : readinessQuery.isError ? (

        <div className="space-y-2">

          <p className="text-sm text-red-400">
            Unable to verify content readiness.
          </p>

          <p className="text-xs text-zinc-500">
            {readinessQuery.error.message}
          </p>

          <button
            type="button"
            onClick={() => {
              void readinessQuery.refetch();
            }}
            className="text-sm text-indigo-400 hover:text-indigo-300"
          >
            Retry
          </button>

        </div>

      ) : readiness ? (

        <>

          <div
            className={`flex items-center gap-2 rounded-lg border p-3 text-sm ${
              downloadAllowed
                ? "border-emerald-500/20 bg-emerald-500/5 text-emerald-400"
                : "border-amber-500/20 bg-amber-500/5 text-amber-400"
            }`}
          >

            {downloadAllowed ? (
              <CheckCircle2 size={17} />
            ) : (
              <AlertTriangle size={17} />
            )}

            {downloadAllowed ? "Manual download available"
              : readiness.ready ? "Editorially approved · Export blocked" : "Export blocked"}

          </div>

          <div className="space-y-2">

            {Object.entries(
              readiness.checks,
            ).map(([name, passed]) => (

              <div
                key={name}
                className="flex items-center gap-2 text-xs"
              >

                {passed ? (
                  <CheckCircle2
                    size={15}
                    className="shrink-0 text-emerald-400"
                  />
                ) : (
                  <XCircle
                    size={15}
                    className="shrink-0 text-red-400"
                  />
                )}

                <span className="text-zinc-300">
                  {CHECK_LABELS[
                    name as keyof PublishingReadiness["checks"]
                  ] ?? formatLabel(name)}
                </span>

              </div>

            ))}

          </div>

          {readiness.blockers.length > 0 && (

            <div className="space-y-2 rounded-lg border border-red-500/20 bg-red-500/5 p-3">

              <p className="text-xs font-medium text-red-400">
                Delivery blockers
              </p>

              {readiness.blockers.map(
                (blocker) => (

                  <p
                    key={blocker}
                    className="text-xs text-zinc-400"
                  >
                    {blocker === "approved"
                      ? "The clip must be approved."
                      : `${
                          CHECK_LABELS[
                            blocker as keyof PublishingReadiness["checks"]
                          ] ?? formatLabel(blocker)
                        } requirement not satisfied.`}
                  </p>

                ),
              )}

            </div>

          )}

          {readiness.export_blockers?.some(k=>k.startsWith("plan_") || ["delivery_history","choose_destination"].includes(k)) &&
            <Link className="text-sm text-indigo-300 underline" href="/schedule#plans">Inspect delivery decisions →</Link>}
          {readiness.export_blockers?.map(issue => <p key={issue} className="text-sm text-amber-300">{handoffMessage(issue)}</p>)}
          {readiness.warnings.length > 0 && (

            <div className="space-y-2 rounded-lg border border-amber-500/20 bg-amber-500/5 p-3">

              <p className="text-xs font-medium text-amber-400">
                Warnings
              </p>

              {readiness.warnings.map(
                (warning, index) => (

                  <p
                    key={`${index}-${warning}`}
                    className="text-xs text-zinc-400"
                  >
                    {warning}
                  </p>

                ),
              )}

            </div>

          )}

          <div className="space-y-2 border-t border-zinc-800 pt-3">

            <p className="text-xs font-medium text-zinc-400">
              Social publishing validation
            </p>

            <div className="flex justify-between gap-3 text-xs">

              <span className="text-zinc-500">
                Platform validation
              </span>

              <span className="text-zinc-300">
                {formatLabel(
                  readiness.platform_validation,
                )}
              </span>

            </div>

            <div className="flex justify-between gap-3 text-xs">

              <span className="text-zinc-500">
                Content rights validation
              </span>

              <span className="text-zinc-300">
                {formatLabel(
                  readiness.content_rights_validation,
                )}
              </span>

            </div>

            <p className="text-xs leading-relaxed text-zinc-500">
              Content readiness alone does not authorize
              social media publication. Automated publishing
              requires additional eligibility checks.
            </p>

          </div>

          <div className="flex items-center justify-between text-xs text-zinc-400">

            <span>
              MP4 · {clip.width} × {clip.height}
            </span>

            <span>
              {formatFileSize(
                clip.file_size_bytes,
              )}
            </span>

          </div>

          {downloadAllowed ? (

            <a
              href={getClipDownloadUrl(
                clip.clip_id,
              )}
              className="flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-3 text-sm font-medium text-white hover:bg-indigo-500"
            >

              <Download size={17} />

              Download MP4

            </a>

          ) : (

            <button
              type="button"
              disabled
              className="flex w-full cursor-not-allowed items-center justify-center gap-2 rounded-lg bg-zinc-800 px-4 py-3 text-sm text-zinc-500"
            >

              <Lock size={16} />

              Download unavailable

            </button>

          )}

        </>

      ) : null}

    </section>
  );
}
