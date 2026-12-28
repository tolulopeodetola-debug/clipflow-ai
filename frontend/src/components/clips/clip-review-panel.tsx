"use client";

import Link from "next/link";
import { getActiveProfileSlug } from "@/lib/profile-store";
import { useEffect, useState } from "react";

import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import {
  CheckCircle2,
  XCircle,
  RotateCcw,
  ClipboardCheck,
  History,
  Loader2,
} from "lucide-react";

import type { Clip } from "./clip-api";

import {
  getClipDetails,
} from "./clip-management-api";

import {
  getReviewHistory,
  submitReviewDecision,
  type ReviewAction,
} from "./clip-review-api";

interface Props {
  clip: Clip;
  navigate?: (direction: number) => void;
  dialog?: boolean;
  onUpdated: (clip: Clip) => void;
}

function formatStatus(status: string) {
  return status
    .replaceAll("_", " ")
    .replace(/^./, (letter) =>
      letter.toUpperCase(),
    );
}

function statusColor(status: string) {
  switch (status) {
    case "approved":
      return "text-emerald-400";

    case "rejected":
      return "text-red-400";

    case "pending_review":
      return "text-amber-400";

    default:
      return "text-zinc-400";
  }
}

function formatDate(value: string) {
  const normalized =
    /(?:Z|[+-]\d{2}:\d{2})$/.test(value)
      ? value
      : `${value}Z`;

  return new Date(normalized).toLocaleString();
}

export function ClipReviewPanel({
  clip,
  onUpdated, navigate, dialog,
}: Props) {
  const queryClient = useQueryClient();

  const draftKey = "clipflow:review:" + getActiveProfileSlug() + ":" + clip.clip_id;
  const [reason, setReason] = useState(() => {
    try { return sessionStorage.getItem(draftKey) ?? ""; } catch { return ""; }
  });
  const [saved, setSaved] = useState(true);
  const [reuse, setReuse] = useState(false);
  const approvedCopy = clip.copies?.find(c => c.review_status === "approved");
  const needsReuse = clip.shared_media || clip.rejected_copy;
  function writeNote(value: string) {
    setReason(value);
    try {
      if (value) sessionStorage.setItem(draftKey, value);
      else sessionStorage.removeItem(draftKey);
      setSaved(true);
    } catch { setSaved(false); }
  }

  const [message, setMessage] = useState("");

  const historyQuery = useQuery({
    queryKey: ["clip-reviews", clip.clip_id],

    queryFn: ({ signal }) =>
      getReviewHistory(clip.clip_id, signal),

    staleTime: 0,
  });

  const currentStatus =
    historyQuery.data?.current_status ??
    clip.review_status;

  const qualityPassed =
    clip.quality_status === "passed" ||
    clip.quality_status === "passed_with_warnings";

  const mutation = useMutation({
    mutationFn: async (action: ReviewAction) => {
      await submitReviewDecision(
        clip.clip_id,
        action,
        reason, reuse, approvedCopy?.clip_id,
      );

      return action;
    },

    onSuccess: async (action) => {
      writeNote("");
      setReuse(false);

      const messages = {
        approve: "Clip approved successfully.",
        reject: approvedCopy ? "Duplicate dismissed. Original approval retained." : "Clip rejected successfully.",
        reopen: "Clip reopened for review.",
      };

      setMessage(messages[action]);

      try {
        const updatedClip = await getClipDetails(
          clip.clip_id,
        );

        queryClient.setQueryData(
          ["clip-details", clip.clip_id],
          updatedClip,
        );

        onUpdated(updatedClip);
      } catch {
        setMessage(
          `${messages[action]} Reopen the preview to refresh its details.`,
        );
      }

      await Promise.all([
        queryClient.invalidateQueries({queryKey: ["ops-health"]}),
        queryClient.invalidateQueries({queryKey: ["approved-clips-for-handoff"]}),
        queryClient.invalidateQueries({queryKey: ["profiles"]}),
        queryClient.invalidateQueries({
          queryKey: ["clip-reviews", clip.clip_id],
        }),

        queryClient.invalidateQueries({
          queryKey: ["clip-details", clip.clip_id],
        }),

        queryClient.invalidateQueries({
          queryKey: ["clip-library"],
        }),

        queryClient.invalidateQueries({
          queryKey: ["clip-library-stats"],
        }),

        queryClient.invalidateQueries({
          queryKey: ["clips"],
        }),
      ]);
    },

    onError: async () => {
      await queryClient.invalidateQueries({
        queryKey: ["clip-reviews", clip.clip_id],
      });
    },
  });

  const disabled =
    mutation.isPending ||
    historyQuery.isPending ||
    historyQuery.isError;

  const cannotApprove = disabled || !qualityPassed || !clip.copies || !!clip.duplicate_occupied ||
    !!clip.handoff_blockers?.includes("media_unavailable") ||
    Boolean(needsReuse && (!reason.trim() || !reuse));
  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.repeat || e.defaultPrevented || disabled ||
          currentStatus !== "pending_review" ||
          (e.target instanceof HTMLElement && e.target.closest("input,textarea,select,video,[contenteditable]"))) return;
      if (e.code !== "KeyA" && e.code !== "KeyR") return;
      e.preventDefault();
      const approve = e.code === "KeyA";
      if (approve && cannotApprove) return;
      if (window.confirm((approve ? "Approve " : approvedCopy ? "Dismiss duplicate " : "Reject ") + clip.title + "?"))
        mutation.mutate(approve ? "approve" : "reject");
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [mutation, cannotApprove, disabled, currentStatus, clip.title, approvedCopy]);

  function handleDecision(action: ReviewAction) {
    if (disabled) return;
    if (action === "reject" && approvedCopy && !window.confirm("Dismiss only this duplicate and keep the approved copy?")) return;

    setMessage("");

    mutation.mutate(action);
  }

  return (
    <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">

      <div className="flex items-center justify-between gap-3">

        <div className="flex items-center gap-2">

          <ClipboardCheck
            size={18}
            className="text-indigo-400"
          />

          <h3 className="text-sm font-semibold">
            Review decision
          </h3>

        </div>

        <span
          className={`text-xs font-medium ${statusColor(currentStatus)}`}
        >
          {formatStatus(currentStatus)}
        </span>

      </div>

      {currentStatus === "pending_review" && (
        <p className="text-xs leading-relaxed text-zinc-400">
          Review the video, metadata and quality report
          before approval. Scheduling is a separate step.
          {!clip.copies && <Link className="mt-2 block text-indigo-300 underline" href={`/reviews?clip=${clip.clip_id}`}>
            Review copies and source permissions →
          </Link>}
        </p>
      )}

      {currentStatus === "approved" && (
        <p className="rounded-lg bg-emerald-500/10 p-3 text-xs text-emerald-400">
          {clip.queued ? <Link href="/schedule" className="underline">Already queued. Manage plans and withdraw unused handoffs in Schedule →</Link>
            : "This clip has been approved. Reopen it to make further metadata changes."}
        </p>
      )}

      {currentStatus === "rejected" && (
        <p className="rounded-lg bg-red-500/10 p-3 text-xs text-red-400">
          This clip has been rejected.
          Reopen it if another review is required.
        </p>
      )}

      {currentStatus === "not_ready" && (
        <p className="text-xs text-amber-400">
          This clip is not ready for review.
        </p>
      )}

      {clip.quality_status === "passed_with_warnings" &&
        currentStatus === "pending_review" && (
          <p className="rounded-lg bg-amber-500/10 p-3 text-xs text-amber-400">
            Quality checks contain warnings.
            Inspect them before approving this clip.
          </p>
      )}

      {currentStatus !== "not_ready" && (
        <div className="space-y-2">

          <label
            htmlFor="review-reason"
            className="text-xs text-zinc-400"
          >
            Review notes {needsReuse && !clip.duplicate_occupied ? "(required for reuse)" : "(optional)"}
          </label>

          <textarea
            id="review-reason"
            rows={3}
            maxLength={2000}
            value={reason}
            disabled={disabled}
            onChange={(event) =>
              writeNote(event.target.value)
            }
            placeholder="Add a reason for your decision..."
            className="w-full rounded-lg border border-zinc-700 bg-zinc-950 p-3 text-sm outline-none focus:border-indigo-500 disabled:opacity-50"
          />

          {currentStatus==="pending_review" && !approvedCopy && <div className="flex flex-wrap gap-2">
            {["Slow start","Missing context","Weak ending","Repetitive"].map(tag=>{
              const mark="["+tag+"]";
              const active=reason.includes(mark);
              return <button type="button" key={tag} aria-pressed={active}
                disabled={disabled || (!active && reason.length+mark.length+1>2000)}
                onClick={()=>writeNote(active?reason.replaceAll(mark,"").trim():(reason+" "+mark).trim())}
                className="rounded-full border border-white/15 px-2 py-1 text-xs aria-pressed:bg-indigo-500/30">{tag}</button>
            })}
            <p className="text-xs text-zinc-400">Three separate rejections with the same tag guide future selections in this profile.</p>
          </div>}
          <p className="text-right text-xs text-zinc-400">
            {!saved ? "Draft unavailable · " : reason.length ? "Draft saved in this tab · " : ""}{reason.length}/2000
          </p>

        </div>
      )}

      {currentStatus === "pending_review" && needsReuse && !clip.duplicate_occupied &&
        <label className="flex gap-2 text-xs text-amber-200"><input type="checkbox" checked={reuse} onChange={e=>setReuse(e.target.checked)}/>
          I reviewed {clip.shared_media ? clip.rejected_copy ? "the previous rejection and use in another profile" : "use in another profile" : "the previous rejection"} and intentionally want to reuse this video.
        </label>}
      {currentStatus === "pending_review" && (
        <div className={`fixed inset-x-0 bottom-0 z-30 border-t border-white/10 bg-[#111117]/98 px-3 pt-3 pb-[max(12px,env(safe-area-inset-bottom))] shadow-[0_-10px_32px_#0003] ${dialog ? "" : "lg:left-64"}`}>
          {cannotApprove && !mutation.isPending && <p role="status" className="mb-1 text-center text-xs text-amber-200">
            {historyQuery.isError ? "Reload to verify review history" : historyQuery.isPending || !clip.copies ?
              "Checking review history…" : !qualityPassed || clip.handoff_blockers?.includes("media_unavailable") ?
              "Check the render before approval" : clip.duplicate_occupied ? "Another copy is already approved or queued" :
              "Add a note and confirm reuse to approve"}
          </p>}
          <div className="mx-auto flex max-w-4xl items-center justify-center gap-2 text-sm font-semibold">
            {navigate && <button type="button" aria-label="Previous" disabled={mutation.isPending}
              onClick={()=>navigate(-1)} className="h-11 shrink-0 rounded-lg border border-white/15 px-3 text-indigo-200">←<span className="hidden sm:inline"> Previous</span></button>}
            <button type="button" disabled={cannotApprove} onClick={()=>handleDecision("approve")}
              className="flex h-11 max-w-56 flex-1 items-center justify-center gap-2 rounded-lg bg-emerald-700 px-2 text-white hover:bg-emerald-600 disabled:opacity-40">
              <CheckCircle2 size={16} className="hidden sm:block"/>Approve
            </button>
            <button type="button" disabled={disabled} onClick={()=>handleDecision("reject")}
              className="flex h-11 max-w-56 flex-1 items-center justify-center gap-2 rounded-lg border border-red-400/30 bg-red-500/10 px-2 text-red-300 hover:bg-red-500/20 disabled:opacity-40">
              <XCircle size={16} className="hidden sm:block"/>{approvedCopy ? "Dismiss copy" : "Reject"}
            </button>
            {navigate && <button type="button" aria-label="Next clip" disabled={mutation.isPending}
              onClick={()=>navigate(1)} className="h-11 shrink-0 rounded-lg border border-white/15 px-3 text-indigo-200"><span className="hidden sm:inline">Next clip </span>→</button>}
          </div>
        </div>
      )}

      {!clip.queued && (currentStatus === "approved" ||
        currentStatus === "rejected") && (

        <button
          type="button"
          disabled={disabled}
          onClick={() => handleDecision("reopen")}
          className="flex w-full items-center justify-center gap-2 rounded-lg border border-zinc-700 px-4 py-2.5 text-sm hover:bg-zinc-800 disabled:opacity-40"
        >
          <RotateCcw size={16} />
          Reopen for review
        </button>

      )}

      {mutation.isPending && (
        <div className="flex items-center gap-2 text-xs text-zinc-400">
          <Loader2
            size={15}
            className="animate-spin"
          />
          Saving review decision...
        </div>
      )}

      {mutation.isError && (
        <p
          role="alert"
          className="rounded-lg bg-red-500/10 p-3 text-sm text-red-400"
        >
          {mutation.error.message}
        </p>
      )}

      {message && (
        <p
          role="status"
          className="rounded-lg bg-emerald-500/10 p-3 text-sm text-emerald-400"
        >
          {message}
        </p>
      )}

      <details className="border-t border-zinc-800 pt-4">

        <summary className="cursor-pointer text-sm font-medium text-indigo-400">

          <span className="inline-flex items-center gap-2">
            <History size={15} />
            Review history
            ({historyQuery.data?.count ?? 0})
          </span>

        </summary>

        <div className="mt-4 space-y-3">

          {historyQuery.isPending ? (

            <p className="text-xs text-zinc-400">
              Loading review history...
            </p>

          ) : historyQuery.isError ? (

            <div className="space-y-2">

              <p className="text-xs text-red-400">
                {historyQuery.error.message}
              </p>

              <button
                type="button"
                onClick={() => historyQuery.refetch()}
                className="text-xs text-indigo-400"
              >
                Retry
              </button>

            </div>

          ) : historyQuery.data.reviews.length === 0 ? (

            <p className="text-xs text-zinc-400">
              No review decisions recorded yet.
            </p>

          ) : (

            [...historyQuery.data.reviews]
              .reverse()
              .map((review) => (

                <div
                  key={review.review_id}
                  className="space-y-2 rounded-lg border border-zinc-800 bg-zinc-950/50 p-3"
                >

                  <div className="flex flex-wrap items-center justify-between gap-2">

                    <span
                      className={`text-xs font-medium ${statusColor(review.new_status)}`}
                    >
                      {formatStatus(review.decision)}
                    </span>

                    <span className="text-xs text-zinc-400">
                      {formatDate(review.created_at)}
                    </span>

                  </div>

                  <p className="text-xs text-zinc-400">
                    {formatStatus(review.previous_status)}
                    {" → "}
                    {formatStatus(review.new_status)}
                  </p>

                  {review.reason && (
                    <p className="whitespace-pre-wrap text-sm text-zinc-300">
                      {review.reason}
                    </p>
                  )}

                  <p className="text-xs text-zinc-600">
                    Reviewer: {review.reviewer_type}
                    {review.reviewer_identifier?.startsWith("owner:reuse:") ? " · Reuse confirmed"
                      : review.reviewer_identifier?.startsWith("owner:duplicate:") ? " · Dismissed duplicate"
                      : review.reviewer_identifier === "owner:withdrawal" ? " · Withdrawn from schedule"
                      : review.reviewer_identifier ? " · " + review.reviewer_identifier : ""}
                  </p>

                </div>

              ))

          )}

        </div>

      </details>

    </section>
  );
}
