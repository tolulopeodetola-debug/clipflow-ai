"use client";

let inMemorySlug: string | undefined;
const STORAGE_KEY = "clipflow_active_profile";
export const PROFILE_CHANGE_EVENT = "clipflow:profile-change";

export function getActiveProfileSlug(): string {
  if (typeof window === "undefined") return "default";
  if (inMemorySlug) return inMemorySlug;
  try {
    const saved = window.sessionStorage.getItem(STORAGE_KEY)?.trim().toLowerCase();
    return saved || "default";
  } catch {
    return "default";
  }
}

export function setActiveProfileSlug(slug: string): void {
  if (typeof window === "undefined") return;
  const clean = slug.trim().toLowerCase() || "default";
  inMemorySlug = clean;
  try {
    window.sessionStorage.setItem(STORAGE_KEY, clean);
  } catch {
    // Ignore storage quota / private mode failures.
  }
  window.dispatchEvent(new CustomEvent(PROFILE_CHANGE_EVENT, { detail: clean }));
}

/** Media elements and download anchors cannot set custom HTTP headers. */
export function profileUrl(url: string): string {
  const result = new URL(url, "http://clipflow.invalid");
  result.searchParams.set("profile", getActiveProfileSlug());
  return result.origin === "http://clipflow.invalid"
    ? result.pathname + result.search + result.hash
    : result.toString();
}
