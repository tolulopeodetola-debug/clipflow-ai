"use client";

import { useSyncExternalStore } from "react";
import { getActiveProfileSlug, PROFILE_CHANGE_EVENT } from "@/lib/profile-store";

function subscribe(notify:()=>void) {
  window.addEventListener(PROFILE_CHANGE_EVENT,notify);
  return ()=>window.removeEventListener(PROFILE_CHANGE_EVENT,notify);
}

export function useActiveProfile() {
  return useSyncExternalStore(subscribe,getActiveProfileSlug,()=>"default");
}
