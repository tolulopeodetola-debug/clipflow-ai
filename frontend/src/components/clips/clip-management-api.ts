import { apiRequest } from "@/lib/api/client";

import type { Clip } from "@/types/api";

export interface ClipMetadataUpdate {
  title?: string;
  description?: string;
  hashtags?: string[];
}

export interface QualityCheck {
  name: string;
  passed: boolean;
  severity: string;
  message: string;
  details?: Record<string, unknown>;
}

export interface QualityReport {
  status: string;

  summary: {
    total_checks: number;
    passed_checks: number;
    failed_checks: number;
    warning_checks: number;
  };

  checks: QualityCheck[];
}

export interface CandidateDetails {
  candidate_id: string;
  source_candidate_id: string;
  title: string;
  hook: string | null;
  summary: string | null;
  reason: string | null;
  start_seconds: number;
  end_seconds: number;
  duration_seconds: number;
  duration_profile: string | null;
  engagement_score: number;
}

export interface ClipDetails extends Clip {
  quality_report: QualityReport | null;
  candidate: CandidateDetails;
}

export function getClipDetails(
  clipId: string,
  signal?: AbortSignal,
) {
  return apiRequest<ClipDetails>(
    `/clips/${encodeURIComponent(clipId)}`,
    { signal },
  );
}

export async function updateClipMetadata(
  clipId: string,
  metadata: ClipMetadataUpdate,
) {
  await apiRequest<unknown>(
    `/clips/${encodeURIComponent(clipId)}/metadata`,
    {
      method: "PATCH",
      body: JSON.stringify(metadata),
    },
  );

  return getClipDetails(clipId);
}
