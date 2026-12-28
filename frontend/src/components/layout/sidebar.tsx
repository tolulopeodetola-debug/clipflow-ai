"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Activity, Scissors } from "lucide-react";
import { navigation, sectionFor, utilities } from "@/config/navigation";
import { useOperations } from "@/hooks/use-dashboard";

export function SectionTabs() {
  const path = usePathname();
  const section = sectionFor(path);
  if (!section?.tabs) return null;
  return <nav aria-label={section.title} className="mb-6 flex flex-wrap gap-x-5 border-b border-white/10 text-sm font-medium">
    {section.tabs.map(([name, url]) => <Link key={url} href={url} aria-current={path === url ? "page" : undefined}
      className={`border-b-2 pb-3 pt-1 ${path === url ? "border-indigo-400 text-indigo-200" : "border-transparent text-zinc-400 hover:text-white"}`}>{name}</Link>)}
  </nav>;
}

export function Sidebar({onNavigate}: {onNavigate?: () => void}) {
  const path = usePathname();
  const ops = useOperations();
  const data = ops.isError ? undefined : ops.data;
  const issues = data?.worker_issues?.length;
  const active = sectionFor(path)?.href ?? path;
  function item({title, href, icon: Icon}: typeof utilities[number]) {
    return <Link key={href} href={href} onClick={onNavigate} aria-current={active === href ? "page" : undefined}
      className={`flex items-center gap-3.5 rounded-xl px-3.5 py-3 text-sm font-medium transition-colors ${active === href ? "bg-indigo-400/15 text-indigo-200" : "text-zinc-400 hover:bg-white/5 hover:text-zinc-100"}`}>
      <Icon size={18} strokeWidth={1.8}/><span className="flex-1">{title}</span>
      {href === "/reviews" && !!data?.review_groups && <span className="rounded-md bg-indigo-400/15 px-2 py-0.5 text-xs text-indigo-200">{data.review_groups}</span>}
    </Link>;
  }
  return <aside className="flex h-full w-64 flex-col overflow-y-auto border-r border-white/8 bg-[#101015] px-4 py-6">
    <Link href="/" onClick={onNavigate} className="mb-10 flex items-center gap-3 px-3 text-xl font-bold tracking-tight">
      <span className="grid size-9 place-items-center rounded-xl bg-indigo-500 text-white"><Scissors size={20}/></span>
      <span>ClipFlow <span className="text-indigo-300">AI</span></span>
    </Link>
    <nav aria-label="Workspace" className="space-y-1">{navigation.map(item)}</nav>
    <div className="mt-auto pt-10">
      <nav aria-label="Tools" className="space-y-1 border-t border-white/10 py-3">{utilities.map(item)}</nav>
      <Link href="/processing#workers" onClick={onNavigate} className="flex items-center gap-3 rounded-xl bg-white/[.04] p-3 text-xs hover:bg-white/10">
        <Activity size={18} className={issues === 0 ? "text-emerald-400" : "text-amber-300"}/>
        <span><strong className="block font-medium">Worker health</strong>
          <span className="mt-1 block text-zinc-400">{issues == null ? "Awaiting status" : issues ? `${issues} need attention` : "All reporting"}</span>
        </span>
      </Link>
    </div>
  </aside>;
}
