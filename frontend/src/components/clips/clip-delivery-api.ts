import { profileUrl } from "@/lib/profile-store";
import { apiRequest } from "@/lib/api/client";

import {
  CLIP_API,
  type Clip,
  type ClipList,
} from "./clip-api";

export interface PublishingReadiness {
  clip_id: string;
  ready: boolean;
  export_ready: boolean;
  export_blockers: string[];
  scope: string;
  review_status: string;
  quality_status: string;

  checks: {
    processing_completed: boolean;
    quality_accepted: boolean;
    approved: boolean;
    valid_title: boolean;
    media_available: boolean;
    media_size_valid: boolean;
  };

  blockers: string[];
  warnings: string[];

  platform_validation: string;
  content_rights_validation: string;
}

export interface PublishingReadyClip extends Clip {
  publishing_readiness: PublishingReadiness;
}

export interface PublishingReadyList
  extends Omit<ClipList, "clips"> {
  clips: PublishingReadyClip[];
}

export function getPublishingReadiness(
  clipId: string,
  signal?: AbortSignal,
) {
  return apiRequest<PublishingReadiness>(
    `/clips/${encodeURIComponent(clipId)}/readiness`,
    { signal },
  );
}

export function getPublishingReadyClips(
  page = 1,
  pageSize = 20,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });

  return apiRequest<PublishingReadyList>(
    `/clips/publishing-ready?${params.toString()}`,
    { signal },
  );
}

export function getClipDownloadUrl(
  clipId: string,
): string {
  return profileUrl(`${CLIP_API}/clips/${encodeURIComponent(
    clipId,
  )}/download`);
}
