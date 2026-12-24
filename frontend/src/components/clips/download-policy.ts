type ClipIdentity = { clip_id: string; review_status: string };

export function canDownload(
  clip: ClipIdentity,
  readiness: (ClipIdentity & { ready: boolean; scope: string }) | undefined,
  failed: boolean,
): boolean {
  return !failed &&
    readiness?.scope === "content_readiness" &&
    readiness.clip_id === clip.clip_id &&
    readiness.ready === true &&
    readiness.review_status === "approved" &&
    clip.review_status === "approved";
}
