export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));

  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remaining = total % 60;

  if (hours > 0) {
    return `${hours}h ${minutes}m ${remaining}s`;
  }

  if (minutes > 0) {
    return `${minutes}m ${remaining}s`;
  }

  return `${remaining}s`;
}

export function formatBytes(bytes: number): string {
  if (bytes >= 1_000_000_000) {
    return `${(bytes / 1_000_000_000).toFixed(2)} GB`;
  }

  if (bytes >= 1_000_000) {
    return `${(bytes / 1_000_000).toFixed(2)} MB`;
  }

  if (bytes >= 1000) {
    return `${(bytes / 1000).toFixed(1)} KB`;
  }

  return `${bytes} B`;
}

export function formatStatus(status: string): string {
  return status
    .replaceAll("_", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

const handoffMessages: Record<string, string> = {
  documented_source_permission_required: "The import confirmation needs supporting evidence.",
  authorization_evidence_missing: "Add proof of permission for this source.",
  authorization_expired: "Source permission has expired.",
  authorization_revoked: "Source permission was revoked.",
  media_unavailable: "The rendered file is missing or has changed.",
  human_hold: "A reviewer has placed this clip on hold.",
  human_approval_required: "Get a current human approval for this clip.",
  final_score_missing: "This clip needs a final score.",
  identical_clip_already_approved_or_queued: "An identical clip is already approved or queued. Inspect the other decision first.",
  reopen_and_confirm_intentional_reuse: "Reopen this clip and document why it should be reused.",
};

export function handoffMessage(reason: string): string {
  return handoffMessages[reason] ?? formatStatus(reason);
}
