"use client";

const STORAGE_KEY = "clipflow_active_profile";
export const PROFILE_CHANGE_EVENT = "clipflow:profile-change";

export function getActiveProfileSlug(): string {
  if (typeof window === "undefined") return "default";
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY)?.trim().toLowerCase();
    return saved || "default";
  } catch {
    return "default";
  }
}

export function setActiveProfileSlug(slug: string): void {
  if (typeof window === "undefined") return;
  const clean = slug.trim().toLowerCase() || "default";
  try {
    window.localStorage.setItem(STORAGE_KEY, clean);
  } catch {
    // Ignore storage quota / private mode failures.
  }
  window.dispatchEvent(new CustomEvent(PROFILE_CHANGE_EVENT, { detail: clean }));
}
