"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Layers, Plus, CheckCircle2, PauseCircle, PlayCircle, Trash2, Edit3, Users } from "lucide-react";

import { apiRequest } from "@/lib/api/client";
import { useActiveProfile } from "@/hooks/use-active-profile";
import {
  setActiveProfileSlug,
} from "@/lib/profile-store";
import { formatStatus } from "@/utils/format";

type ProfileAccount = {
  id: string;
  platform: string;
  handle: string;
  timezone: string;
  daily_limit: number;
  spacing_minutes: number;
  connected: boolean;
  brand_handle: string | null;
};

type ContentProfile = {
  id: string;
  name: string;
  slug: string;
  is_default: boolean;
  category: string;
  niche: string;
  description: string;
  status: "active" | "paused" | "archived";
  sources_config: {
    seed_creators: string[];
    seed_channels: string[];
    keywords: string[];
  };
  clipping_rules: {
    min_clip_seconds: number;
    max_clip_seconds: number;
    max_clips_per_video: number;
    selection_criteria: string;
  };
  branding: {
    watermark_handle: string | null;
    framing_mode: "pad" | "blur_fill" | "smart_crop";
    caption_style: "bold_yellow" | "clean_white" | "neon_cyan" | "minimal_lower";
    audio_loudnorm: boolean;
  };
  publishing: {
    daily_post_target: number;
    review_mode: "human_review" | "hybrid_autopilot" | "full_autopilot";
  };
  stats: {
    sources_count: number;
    videos_count: number;
    active_jobs_count: number;
    supervisor_status?: string | null;
    jobs: Partial<Record<"running" | "queued" | "failed" | "interrupted", number>>;
    clips_count: number;
    approved_clips_count: number;
    destinations_count: number;
    connected_accounts_count: number;
    planned_exports_count: number;
    verified_views: number | null;
    next_export_at: string | null;
    last_verified_at: string | null;
    permissions_to_verify: number;
    overdue_exports: number;
    pending_reviews: number;
    review_groups: number;
    processing_seconds: number | null;
    new_segments_last_24h: number;
    median_processing_seconds: number | null;
    processing_samples: number;
    duplicate_records: number;
    unique_media: number;
    auto_sourcing_enabled: boolean;
    auto_sourcing_inactivity_days: number;
    accounts: ProfileAccount[];
  };
  created_at: string | null;
  updated_at: string | null;
};

type ProfilePreset = {
  category: string;
  niche: string;
  description: string;
  min_clip_seconds: number;
  max_clip_seconds: number;
  max_clips_per_video: number;
  selection_criteria: string;
  framing_mode: "pad" | "blur_fill" | "smart_crop";
  caption_style: "bold_yellow" | "clean_white" | "neon_cyan" | "minimal_lower";
  audio_loudnorm: boolean;
  daily_post_target: number;
  review_mode: "human_review" | "hybrid_autopilot" | "full_autopilot";
  keywords: string[];
};

type ProfilesResponse = {
  workers: { name: string; mode?: string; status: string; concurrency?: number }[];
  profiles: ContentProfile[];
  totals: {
    total_profiles: number;
    active_profiles: number;
    total_accounts: number;
    connected_accounts: number;
    total_clips: number;
    total_planned_exports: number;
  };
  presets: ProfilePreset[];
};

const field = "mt-1 w-full rounded-lg border border-zinc-700 bg-zinc-950 p-2 text-sm text-zinc-100";
const btnPrimary = "rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold hover:bg-indigo-500 disabled:opacity-40";
const btnSecondary = "rounded-lg border border-zinc-700 px-3 py-1.5 text-xs font-medium hover:bg-zinc-800 disabled:opacity-40";

function parseCsvList(raw: string): string[] {
  return raw
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export default function ProfilesPage() {
  const client = useQueryClient();
  const activeSlug = useActiveProfile();
  const [showCreate, setShowCreate] = useState(false);
  const [rate, setRate] = useState("");
  const [income,setIncome]=useState<Record<string,string>>({});
  const [extra,setExtra]=useState<Record<string,string>>({});
  const [editing, setEditing] = useState<ContentProfile | null>(null);
  const [selectedPreset, setSelectedPreset] = useState<ProfilePreset | null>(null);

  const query = useQuery({
    queryKey: ["profiles"],
    queryFn: ({ signal }) => apiRequest<ProfilesResponse>("/profiles", { signal }),
    refetchInterval: 30000,
  });

  const createMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      apiRequest<ContentProfile>("/profiles", {
        method: "POST",
        body: JSON.stringify(payload),
      }),
    onSuccess: (created) => {
      setShowCreate(false);
      setSelectedPreset(null);
      setActiveProfileSlug(created.slug);
      void client.invalidateQueries();
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ slug, payload }: { slug: string; payload: Record<string, unknown> }) =>
      apiRequest<ContentProfile>(`/profiles/${slug}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      }),
    onSuccess: () => {
      setEditing(null);
      void client.invalidateQueries();
    },
  });

  const archiveMutation = useMutation({
    mutationFn: (slug: string) =>
      apiRequest(`/profiles/${slug}`, { method: "DELETE" }),
    onSuccess: (_res, slug) => {
      if (activeSlug === slug) {
        setActiveProfileSlug("default");
      }
      void client.invalidateQueries();
    },
  });

  const data = query.data;
  const presets = data?.presets ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2.5 text-3xl font-bold">
            <Layers className="h-7 w-7 text-indigo-400" />
            Profiles
          </h1>
          <p className="mt-1 text-sm text-zinc-400">
            Manage sources, branding, schedules and accounts for each profile.
          </p>
        </div>
        <button
          type="button"
          className={btnPrimary + " flex items-center gap-2"}
          onClick={() => {
            setEditing(null);
            setShowCreate((v) => !v);
          }}
        >
          <Plus className="h-4 w-4" />
          {showCreate ? "Close builder" : "New profile"}
        </button>
      </div>

      {data && <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm text-zinc-400">
        <span>Active profiles · {data.totals.active_profiles}</span>
        <span>Connected accounts · {data.totals.connected_accounts}</span>
        <span>Planned exports · {data.totals.total_planned_exports}</span>
      </div>}

      {data?.profiles.length ? <section className="space-y-4 rounded-2xl border border-white/10 bg-[#141419] p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div><h2 className="font-semibold">Portfolio · Last 24 hours</h2>
            <p className="mt-1 text-sm text-zinc-400">Completed jobs and first-time source intervals. Queue counts are current.</p>
          </div>
          <label className="text-sm text-zinc-300">USD per job-hour
            <input type="number" step="0.01" min="0" placeholder="Optional" value={rate} onChange={e=>setRate(e.target.value)}
              className="ml-2 w-24 rounded-lg border border-white/15 bg-zinc-950 p-2"/>
          </label>
        </div>
        <div className="divide-y divide-white/10">{data.profiles.map(({slug,name,stats})=>{
          const cost = rate !== "" && Number(rate)>=0 && stats.processing_seconds != null ? Number(rate)*stats.processing_seconds/3600 : null;
          const revenue=income[slug];
          const other=extra[slug];
          const net = cost!=null && revenue && other && Number(revenue)>=0 && Number(other)>=0 ?
            Number(revenue)-Number(other)-cost : null;
          return <div key={slug} className="grid grid-cols-2 gap-3 py-3 text-sm sm:grid-cols-3 xl:grid-cols-6">
            <Link href="/processing" onClick={()=>setActiveProfileSlug(slug)} className="self-center break-words font-medium text-indigo-300">{name} →</Link>
            {[["Running / queued", (stats.jobs.running ?? 0)+" / "+(stats.jobs.queued ?? 0)],["Jobs", stats.processing_samples],
              ["New segments",stats.new_segments_last_24h],["Median job",stats.median_processing_seconds == null ? "—" : stats.median_processing_seconds+"s"],
              ["Est. compute",cost == null ? "—" : "$"+cost.toFixed(2)]].map(([label,value])=>
                <div key={label}><p className="text-xs text-zinc-400">{label}</p><p className="mt-1 font-semibold tabular-nums">{value}</p></div>)}
            <details className="col-span-full text-sm text-zinc-300">
              <summary>Estimate net earnings · {name}</summary>
              <div className="mt-3 flex flex-wrap items-end gap-3">
                <label>Revenue (USD)<input className={field+" block w-32"} type="number" min="0" step=".01" value={revenue??""} onChange={e=>setIncome({...income,[slug]:e.target.value})}/></label>
                <label>Other costs (USD)<input className={field+" block w-32"} type="number" min="0" step=".01" value={other??""} onChange={e=>setExtra({...extra,[slug]:e.target.value})}/></label>
                <span>{net==null?"Enter both amounts and a rate. Requires measured job time.":"Est. net $"+net.toFixed(2)}</span>
              </div>
              <p className="mt-2 text-xs text-zinc-400">Last 24 hours only. Amounts stay on this page. Include all costs besides measured compute in other costs.</p>
            </details>
          </div>;
        })}</div>
        <p className="text-xs leading-5 text-zinc-400">Estimate uses your optional rate and summed completed job time, including overlapping jobs. Excludes provider charges.</p>
      </section> : null}

      {showCreate && (
        <section className="space-y-4 rounded-xl border border-indigo-500/40 bg-zinc-900 p-6">
          <div>
            <h2 className="text-lg font-semibold">Create new content brand profile</h2>
            <p className="mt-1 text-xs text-zinc-400">
              Start from a niche preset template or customize every rule below. Switching to the new profile immediately isolates all screens to that brand.
            </p>
          </div>

          <div className="flex flex-wrap gap-2">
            {presets.map((preset) => (
              <button
                key={preset.category}
                type="button"
                onClick={() => setSelectedPreset(preset)}
                className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${
                  selectedPreset?.category === preset.category
                    ? "border-indigo-500 bg-indigo-600/20 text-indigo-200"
                    : "border-zinc-700 bg-zinc-950 text-zinc-300 hover:bg-zinc-800"
                }`}
              >
                {preset.category}
              </button>
            ))}
          </div>

          <form
            key={selectedPreset?.category ?? "custom"}
            className="grid gap-4 text-sm md:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              const fd = new FormData(e.currentTarget);
              createMutation.mutate({
                name: String(fd.get("name") || "").trim(),
                slug: String(fd.get("slug") || "").trim() || null,
                category: String(fd.get("category") || "Custom Niche").trim(),
                niche: String(fd.get("niche") || "").trim() || null,
                description: String(fd.get("description") || "").trim(),
                seed_creators: parseCsvList(String(fd.get("seed_creators") || "")),
                seed_channels: parseCsvList(String(fd.get("seed_channels") || "")),
                keywords: parseCsvList(String(fd.get("keywords") || "")),
                min_clip_seconds: Number(fd.get("min_clip_seconds") || 30),
                max_clip_seconds: Number(fd.get("max_clip_seconds") || 90),
                max_clips_per_video: Number(fd.get("max_clips_per_video") || 5),
                selection_criteria: String(fd.get("selection_criteria") || "").trim(),
                watermark_handle: String(fd.get("watermark_handle") || "").trim() || null,
                framing_mode: String(fd.get("framing_mode") || "blur_fill"),
                caption_style: String(fd.get("caption_style") || "bold_yellow"),
                audio_loudnorm: fd.has("audio_loudnorm"),
                daily_post_target: Number(fd.get("daily_post_target") || 3),
                review_mode: String(fd.get("review_mode") || "hybrid_autopilot"),
                auto_sourcing_enabled: fd.has("auto_sourcing_enabled"),
                auto_sourcing_inactivity_days: Number(fd.get("auto_sourcing_inactivity_days") || 3),
              });
            }}
          >
            <label>
              Profile / Brand Name *
              <input name="name" required maxLength={200} className={field} placeholder="e.g. Premier League Daily Clips" />
            </label>
            <label>
              URL Slug (optional, auto-generated)
              <input name="slug" maxLength={64} className={field} placeholder="e.g. premier-league-clips" />
            </label>
            <label>
              Category
              <input name="category" required maxLength={80} className={field} defaultValue={selectedPreset?.category ?? "Custom Niche"} />
            </label>
            <label>
              Niche Focus
              <input name="niche" maxLength={200} className={field} defaultValue={selectedPreset?.niche ?? ""} placeholder="e.g. Premier League & Champions League" />
            </label>
            <label className="md:col-span-2">
              Description
              <input name="description" maxLength={2000} className={field} defaultValue={selectedPreset?.description ?? ""} />
            </label>
            <label>
              Seed Creators / Influencers (comma-separated)
              <input name="seed_creators" className={field} placeholder="e.g. Fabrizio Romano, Gary Neville" />
            </label>
            <label>
              Seed YouTube Channel IDs / Handles (comma-separated)
              <input name="seed_channels" className={field} placeholder="e.g. UC..., @SkySportsPremierLeague" />
            </label>
            <label className="md:col-span-2">
              Discovery Keywords (comma-separated)
              <input name="keywords" className={field} defaultValue={(selectedPreset?.keywords ?? []).join(", ")} />
            </label>
            <div className="grid grid-cols-3 gap-2">
              <label>
                Min sec
                <input type="number" name="min_clip_seconds" min={10} max={90} defaultValue={selectedPreset?.min_clip_seconds ?? 30} className={field} />
              </label>
              <label>
                Max sec
                <input type="number" name="max_clip_seconds" min={15} max={180} defaultValue={selectedPreset?.max_clip_seconds ?? 90} className={field} />
              </label>
              <label>
                Max clips
                <input type="number" name="max_clips_per_video" min={1} max={10} defaultValue={selectedPreset?.max_clips_per_video ?? 5} className={field} />
              </label>
            </div>
            <label>
              Brand Watermark Handle (optional)
              <input name="watermark_handle" maxLength={24} className={field} placeholder="@PremierClipsHQ" />
            </label>
            <label className="md:col-span-2">
              AI Clip Selection Criteria
              <textarea name="selection_criteria" rows={2} className={field} defaultValue={selectedPreset?.selection_criteria ?? ""} />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label>
                Framing style
                <select name="framing_mode" className={field} defaultValue={selectedPreset?.framing_mode ?? "blur_fill"}>
                  <option value="blur_fill">Blur Fill (9:16)</option>
                  <option value="smart_crop">Smart Crop (Face Track)</option>
                  <option value="pad">Classic Pad</option>
                </select>
              </label>
              <label>
                Caption style
                <select name="caption_style" className={field} defaultValue={selectedPreset?.caption_style ?? "bold_yellow"}>
                  <option value="bold_yellow">Bold Yellow</option>
                  <option value="clean_white">Clean White</option>
                  <option value="neon_cyan">Neon Cyan</option>
                  <option value="minimal_lower">Minimal Lower</option>
                </select>
              </label>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label>
                Daily goal (planning only)
                <input type="number" name="daily_post_target" min={1} max={50} defaultValue={selectedPreset?.daily_post_target ?? 3} className={field} />
              </label>
              <label>
                Review mode
                <select name="review_mode" className={field} defaultValue={selectedPreset?.review_mode ?? "hybrid_autopilot"}>
                  <option value="human_review">Human Review</option>
                  <option value="hybrid_autopilot">Hybrid review</option>
                </select>
                <span className="block pt-1 text-xs text-zinc-400">Changing review mode pauses automation. Enable it separately in Autopilot.</span>
              </label>
            </div>
            <div className="flex flex-wrap items-center gap-4 md:col-span-2">
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" name="audio_loudnorm" defaultChecked={selectedPreset?.audio_loudnorm ?? true} />
                Normalize audio (-14 LUFS)
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" name="auto_sourcing_enabled" />
                Enable inactivity YouTube auto-sourcing
              </label>
              <label className="flex items-center gap-2 text-xs">
                After
                <input type="number" name="auto_sourcing_inactivity_days" min={1} max={30} defaultValue={3} className="w-16 rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-xs" />
                idle days
              </label>
            </div>

            {createMutation.error && (
              <p role="alert" className="text-sm text-red-300 md:col-span-2">{createMutation.error.message}</p>
            )}

            <div className="flex gap-2 md:col-span-2">
              <button type="submit" disabled={createMutation.isPending} className={btnPrimary}>
                {createMutation.isPending ? "Creating profile…" : "Create profile & switch to it"}
              </button>
              <button type="button" className={btnSecondary} onClick={() => setShowCreate(false)}>
                Cancel
              </button>
            </div>
          </form>
        </section>
      )}

      {editing && (
        <section className="space-y-4 rounded-xl border border-amber-500/40 bg-zinc-900 p-6">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">Edit profile · {editing.name}</h2>
            <button type="button" className={btnSecondary} onClick={() => setEditing(null)}>Close</button>
          </div>
          <form
            key={editing.id}
            className="grid gap-4 text-sm md:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              const fd = new FormData(e.currentTarget);
              const wm = String(fd.get("watermark_handle") || "").trim();
              updateMutation.mutate({
                slug: editing.slug,
                payload: {
                  name: String(fd.get("name") || "").trim(),
                  category: String(fd.get("category") || "").trim(),
                  niche: String(fd.get("niche") || "").trim(),
                  description: String(fd.get("description") || "").trim(),
                  seed_creators: parseCsvList(String(fd.get("seed_creators") || "")),
                  seed_channels: parseCsvList(String(fd.get("seed_channels") || "")),
                  keywords: parseCsvList(String(fd.get("keywords") || "")),
                  min_clip_seconds: Number(fd.get("min_clip_seconds") || 30),
                  max_clip_seconds: Number(fd.get("max_clip_seconds") || 90),
                  max_clips_per_video: Number(fd.get("max_clips_per_video") || 5),
                  selection_criteria: String(fd.get("selection_criteria") || "").trim(),
                  watermark_handle: wm || null,
                  clear_watermark: !wm,
                  framing_mode: String(fd.get("framing_mode") || "blur_fill"),
                  caption_style: String(fd.get("caption_style") || "bold_yellow"),
                  audio_loudnorm: fd.has("audio_loudnorm"),
                  daily_post_target: Number(fd.get("daily_post_target") || 3),
                  ...(fd.get("review_mode") !== (editing.publishing.review_mode === "human_review" ? "human_review" : "hybrid_autopilot")
                    ? {review_mode: String(fd.get("review_mode"))} : {}),
                  auto_sourcing_enabled: fd.has("auto_sourcing_enabled"),
                  auto_sourcing_inactivity_days: Number(fd.get("auto_sourcing_inactivity_days") || 3),
                },
              });
            }}
          >
            <label>
              Name
              <input name="name" required defaultValue={editing.name} className={field} />
            </label>
            <label>
              Category
              <input name="category" required defaultValue={editing.category} className={field} />
            </label>
            <label>
              Niche
              <input name="niche" required defaultValue={editing.niche} className={field} />
            </label>
            <label>
              Watermark Handle
              <input name="watermark_handle" maxLength={24} defaultValue={editing.branding.watermark_handle ?? ""} className={field} />
            </label>
            <label className="md:col-span-2">
              Description
              <input name="description" defaultValue={editing.description} className={field} />
            </label>
            <label>
              Seed Creators
              <input name="seed_creators" defaultValue={editing.sources_config.seed_creators.join(", ")} className={field} />
            </label>
            <label>
              Seed Channels
              <input name="seed_channels" defaultValue={editing.sources_config.seed_channels.join(", ")} className={field} />
            </label>
            <label className="md:col-span-2">
              Keywords
              <input name="keywords" defaultValue={editing.sources_config.keywords.join(", ")} className={field} />
            </label>
            <div className="grid grid-cols-3 gap-2">
              <label>
                Min sec
                <input type="number" name="min_clip_seconds" min={10} max={90} defaultValue={editing.clipping_rules.min_clip_seconds} className={field} />
              </label>
              <label>
                Max sec
                <input type="number" name="max_clip_seconds" min={15} max={180} defaultValue={editing.clipping_rules.max_clip_seconds} className={field} />
              </label>
              <label>
                Max clips
                <input type="number" name="max_clips_per_video" min={1} max={10} defaultValue={editing.clipping_rules.max_clips_per_video} className={field} />
              </label>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label>
                Framing
                <select name="framing_mode" defaultValue={editing.branding.framing_mode} className={field}>
                  <option value="blur_fill">Blur Fill</option>
                  <option value="smart_crop">Smart Crop</option>
                  <option value="pad">Pad</option>
                </select>
              </label>
              <label>
                Captions
                <select name="caption_style" defaultValue={editing.branding.caption_style} className={field}>
                  <option value="bold_yellow">Bold Yellow</option>
                  <option value="clean_white">Clean White</option>
                  <option value="neon_cyan">Neon Cyan</option>
                  <option value="minimal_lower">Minimal Lower</option>
                </select>
              </label>
            </div>
            <label className="md:col-span-2">
              AI Selection Criteria
              <textarea name="selection_criteria" rows={2} defaultValue={editing.clipping_rules.selection_criteria} className={field} />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label>
                Daily goal (planning only)
                <input type="number" name="daily_post_target" min={1} max={50} defaultValue={editing.publishing.daily_post_target} className={field} />
              </label>
              <label>
                Review mode
                <select name="review_mode" defaultValue={editing.publishing.review_mode === "human_review" ? "human_review" : "hybrid_autopilot"} className={field}>
                  <option value="human_review">Human Review</option>
                  <option value="hybrid_autopilot">Hybrid review</option>
                </select>
                <span className="block pt-1 text-xs text-zinc-400">Changing review mode pauses automation. Enable it separately in Autopilot.</span>
              </label>
            </div>
            <div className="flex flex-wrap items-center gap-4">
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" name="audio_loudnorm" defaultChecked={editing.branding.audio_loudnorm} />
                Loudnorm (-14 LUFS)
              </label>
              <label className="flex items-center gap-2 text-xs">
                <input type="checkbox" name="auto_sourcing_enabled" defaultChecked={editing.stats.auto_sourcing_enabled} />
                Auto-sourcing
              </label>
              <label className="flex items-center gap-1.5 text-xs">
                Idle days
                <input type="number" name="auto_sourcing_inactivity_days" min={1} max={30} defaultValue={editing.stats.auto_sourcing_inactivity_days} className="w-16 rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-xs" />
              </label>
            </div>
            {updateMutation.error && (
              <p role="alert" className="text-sm text-red-300 md:col-span-2">{updateMutation.error.message}</p>
            )}
            <div className="flex gap-2 md:col-span-2">
              <button type="submit" disabled={updateMutation.isPending} className={btnPrimary}>
                {updateMutation.isPending ? "Saving…" : "Save changes"}
              </button>
              <button type="button" className={btnSecondary} onClick={() => setEditing(null)}>Cancel</button>
            </div>
          </form>
        </section>
      )}

      {query.isPending && <p className="text-sm text-zinc-400">Loading content profiles…</p>}
      {query.error && <p role="alert" className="text-sm text-red-300">{query.error.message}</p>}

      {(archiveMutation.error || (updateMutation.error && !editing)) && <p role="alert" className="text-red-300">{(archiveMutation.error ?? updateMutation.error)?.message}</p>}
      <div className="space-y-3">
        {(data?.profiles ?? []).map((profile) => {
          const isCurrent = profile.slug === activeSlug;
          const stats = profile.stats;
          const jobIssues = (stats.jobs.failed ?? 0) + (stats.jobs.interrupted ?? 0);
          const time = (date: string | null) => date ? new Date(date).toLocaleString(undefined, {month:"short",day:"numeric",hour:"numeric",minute:"2-digit"}) : "—";
          const jump = () => { if (!isCurrent) setActiveProfileSlug(profile.slug); };
          return (
            <article
              key={profile.id}
              className={`space-y-4 rounded-xl border p-5 ${
                isCurrent
                  ? "border-indigo-500/70 bg-indigo-950/15"
                  : "border-zinc-800 bg-zinc-900"
              }`}
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 grow basis-60">
                  <div className="flex flex-wrap items-center gap-2">
                    <span aria-hidden className="grid size-10 shrink-0 place-items-center rounded-xl text-sm font-bold text-white"
                      style={{backgroundColor:`hsl(${Array.from(profile.slug).reduce((h,x)=>(h*31+x.charCodeAt(0))%360, 210)} 45% 37%)`}}>
                      {profile.name.trim().split(/\s+/).slice(0,2).map(word=>word[0]).join("").toUpperCase()}
                    </span>
                    <h2 className="text-lg font-semibold text-white">{profile.name}</h2>
                    <span className="rounded-full border border-zinc-700 bg-zinc-950 px-2.5 py-0.5 text-[11px] text-indigo-300">
                      {profile.category}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                        profile.status === "active"
                          ? "bg-emerald-500/15 text-emerald-300"
                          : "bg-amber-500/15 text-amber-300"
                      }`}
                    >
                      {formatStatus(profile.status)}
                    </span>
                    {isCurrent && (
                      <span className="flex items-center gap-1 rounded-full bg-indigo-600/30 px-2 py-0.5 text-[11px] font-medium text-indigo-200">
                        <CheckCircle2 className="h-3 w-3" /> Active view
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-xs text-zinc-400">
                    {profile.niche} · slug <span className="font-mono text-zinc-300">{profile.slug}</span>
                  </p>
                  {profile.description && (
                    <p className="mt-1.5 text-xs text-zinc-400">{profile.description}</p>
                  )}
                </div>

                <div className="flex flex-wrap gap-1.5">
                  {!isCurrent && (
                    <button
                      type="button"
                      className={btnPrimary + " !px-3 !py-1.5 !text-xs"}
                      onClick={() => setActiveProfileSlug(profile.slug)}
                    >
                      Switch to profile
                    </button>
                  )}
                  <button
                    type="button"
                    className={btnSecondary + " flex items-center gap-1"}
                    onClick={() => {
                      setShowCreate(false);
                      setEditing(profile);
                      window.scrollTo({top:0});
                    }}
                  >
                    <Edit3 className="h-3.5 w-3.5" /> Edit
                  </button>
                  <button
                    type="button"
                    className={btnSecondary + " flex items-center gap-1"}
                    disabled={updateMutation.isPending}
                    onClick={() =>
                      updateMutation.mutate({
                        slug: profile.slug,
                        payload: { status: profile.status === "active" ? "paused" : "active" },
                      })
                    }
                  >
                    {profile.status === "active" ? (
                      <>
                        <PauseCircle className="h-3.5 w-3.5" /> Pause
                      </>
                    ) : (
                      <>
                        <PlayCircle className="h-3.5 w-3.5" /> Resume
                      </>
                    )}
                  </button>
                  {!profile.is_default && (
                    <button
                      type="button"
                      aria-label={`Archive ${profile.name}`}
                      className="rounded-lg border border-red-900/60 px-2.5 py-1.5 text-xs text-red-300 hover:bg-red-950/50"
                      onClick={() => {
                        if (window.confirm(`Archive profile "${profile.name}"? Historical data is preserved.`)) {
                          archiveMutation.mutate(profile.slug);
                        }
                      }}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4 rounded-xl bg-black/25 p-4 text-sm sm:grid-cols-3 xl:grid-cols-6">
                {[
                  ["Running / queued", (stats.jobs.running ?? 0) + " / " + (stats.jobs.queued ?? 0), "/processing"],
                  ["Review groups", stats.review_groups, "/reviews"],
                  ["Approved", stats.approved_clips_count, "/clips"],
                  ["Next export", time(stats.next_export_at), "/schedule"],
                  ["Last verified", time(stats.last_verified_at), "/schedule"],
                  ["Verified views", stats.verified_views?.toLocaleString() ?? "—", "/analytics"],
                ].map(([label,value,href]) => <Link key={label} href={String(href)} onClick={jump} className="hover:text-indigo-300">
                  <span className="block text-xs text-zinc-400">{label}</span><span className="mt-1 block font-semibold tabular-nums">{value}</span>
                </Link>)}
              </div>
              <div className="flex flex-wrap items-center gap-3 text-xs text-amber-300">
                {stats.duplicate_records > 0 && <Link href="/clips" onClick={jump}>{stats.unique_media} unique videos · {stats.duplicate_records} repeated renders →</Link>}
                {stats.overdue_exports > 0 && <Link href="/schedule" onClick={jump}>Past due · {stats.overdue_exports} →</Link>}
                {stats.permissions_to_verify > 0 && <Link href="/sources#permissions" onClick={jump}>{stats.permissions_to_verify} permissions to verify →</Link>}
                {jobIssues > 0 && <Link href="/processing" onClick={jump}>{jobIssues} failed or interrupted jobs →</Link>}
                {stats.videos_count === 0 && <Link href="/sources" onClick={jump}>Add a source →</Link>}
                {!stats.connected_accounts_count && <Link href="/accounts" onClick={jump}>No connected accounts →</Link>}
              </div>
              <details className="text-xs text-zinc-400">
                <summary>Profile details and accounts</summary>
                <p className="my-3">{stats.videos_count} videos · {stats.clips_count} clips · Goal {profile.publishing.daily_post_target}/day · {profile.publishing.review_mode === "human_review" ? "Human review" : "Hybrid review"} · {formatStatus(profile.branding.caption_style)} captions</p>
                <p className="my-3">Last supervisor pass · {stats.supervisor_status ? formatStatus(stats.supervisor_status) : "No recent report"}</p>
              <div className="space-y-1.5 border-t border-zinc-800 pt-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="flex items-center gap-1.5 font-medium text-zinc-300">
                    <Users className="h-3.5 w-3.5 text-zinc-400" />
                    Connected Social Accounts ({profile.stats.connected_accounts_count}/{profile.stats.destinations_count})
                  </span>
                  <Link
                    href="/accounts"
                    onClick={() => setActiveProfileSlug(profile.slug)}
                    className="text-indigo-300 hover:underline"
                  >
                    Connect / map accounts →
                  </Link>
                </div>
                {profile.stats.accounts.length === 0 ? (
                  <p className="text-xs text-zinc-500">No social destinations assigned to this profile yet.</p>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {profile.stats.accounts.map((acc) => (
                      <span
                        key={acc.id}
                        className="flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1 text-xs"
                      >
                        <span
                          className={`h-1.5 w-1.5 rounded-full ${
                            acc.connected ? "bg-emerald-400" : "bg-zinc-600"
                          }`}
                        />
                        <span className="text-zinc-200">{acc.platform}</span>
                        <span className="text-zinc-400">@{acc.handle}</span>
                      </span>
                    ))}
                  </div>
                )}
              </div>
              </details>
            </article>
          );
        })}
      </div>
      {data?.workers && <section className="space-y-3 text-xs text-zinc-400">
        <h2 className="text-sm font-semibold text-zinc-200">Shared workers</h2>
        <div className="flex flex-wrap gap-2">{data.workers.map(w => <span key={w.name} className="rounded-lg border border-white/10 px-3 py-2">
          {formatStatus(w.name)} · {w.status === "healthy" && w.mode === "preview" ? "Preview healthy" : w.status === "healthy" && w.mode === "execution" ? "Execution active" : formatStatus(w.status)} {w.concurrency && `· ${w.concurrency} slots`}
        </span>)}</div>
        <p>Each tab has its own profile. Pausing stops new work while running jobs finish. Queued jobs stay in place.</p>
      </section>}
    </div>
  );
}
