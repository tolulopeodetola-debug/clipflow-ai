import { apiRequest } from "@/lib/api/client";

import type { ReviewStatus } from "@/types/api";

export type ReviewAction =
  | "approve"
  | "reject"
  | "reopen";

export interface ReviewDecision {
  review_id: string;
  clip_id: string;
  decision: "approved" | "rejected" | "reopened";
  previous_status: ReviewStatus;
  new_status: ReviewStatus;
  reviewer_type: "human" | "automation";
  reviewer_identifier: string | null;
  reason: string | null;
  created_at: string;
}

export interface ReviewHistory {
  clip_id: string;
  current_status: ReviewStatus;
  count: number;
  reviews: ReviewDecision[];
}

export function getReviewHistory(
  clipId: string,
  signal?: AbortSignal,
) {
  return apiRequest<ReviewHistory>(
    `/clips/${encodeURIComponent(clipId)}/reviews`,
    { signal },
  );
}

export async function submitReviewDecision(
  clipId: string,
  action: ReviewAction,
  reason?: string,
  confirmReuse = false,
  duplicateOf?: string,
) {
  return apiRequest<unknown>(
    `/clips/${encodeURIComponent(clipId)}/${action}`,
    {
      method: "POST",
      body: JSON.stringify({
        reason: reason?.trim() || null,
        duplicate_of: action === "reject" ? duplicateOf : undefined,
        confirm_reuse: action === "approve" && confirmReuse,
      }),
    },
  );
}
