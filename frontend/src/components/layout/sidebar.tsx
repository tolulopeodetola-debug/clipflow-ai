"use client";

import Link from "next/link";

import { usePathname } from "next/navigation";

import { Scissors } from "lucide-react";

import { navigation } from "@/config/navigation";

export function Sidebar({
  onNavigate,
}: {
  onNavigate?: () => void;
}) {
  const pathname = usePathname();

  return (
    <aside className="flex h-full w-64 flex-col border-r border-zinc-800 bg-zinc-950">

      <div className="flex h-20 items-center gap-3 px-6">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-600">
          <Scissors className="h-5 w-5 text-white" />
        </div>

        <div>
          <div className="font-bold text-white">
            ClipFlow AI
          </div>
          <div className="text-xs text-zinc-500">
            Creator workspace
          </div>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-3 py-4">
        {navigation.map((group) => (
          <div key={group.label} className="mb-7">

            <p className="mb-3 px-3 text-[10px] font-semibold uppercase tracking-widest text-zinc-500">
              {group.label}
            </p>

            <nav className="space-y-1">
              {group.items.map((item) => {
                const Icon = item.icon;

                const active =
                  pathname === item.href ||
                  (
                    item.href !== "/" &&
                    pathname.startsWith(
                      `${item.href}/`
                    )
                  );

                const content = (
                  <>
                    <Icon className="h-4 w-4 shrink-0" />
                    <span className="flex-1">
                      {item.title}
                    </span>

                    {!item.available && (
                      <span className="text-[9px] text-zinc-600">
                        Soon
                      </span>
                    )}
                  </>
                );

                const classes =
                  "flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm";

                if (!item.available) {
                  return (
                    <div
                      key={item.href}
                      aria-disabled="true"
                      className={`${classes} cursor-not-allowed text-zinc-500`}
                    >
                      {content}
                    </div>
                  );
                }

                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    onClick={onNavigate}
                    className={`${classes} ${
                      active
                        ? "bg-indigo-500/15 text-indigo-300"
                        : "text-zinc-400 hover:bg-zinc-900 hover:text-white"
                    }`}
                  >
                    {content}
                  </Link>
                );
              })}
            </nav>
          </div>
        ))}
      </div>

      <div className="border-t border-zinc-800 p-4">
        <div className="rounded-lg bg-zinc-900 p-3">
          <p className="text-sm font-medium text-zinc-200">
            Default Workspace
          </p>
          <p className="mt-1 text-xs text-zinc-500">
            Local development · V1
          </p>
        </div>
      </div>
    </aside>
  );
}
