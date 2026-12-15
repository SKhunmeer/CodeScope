"use client";

import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { safeRedirect, useAuth } from "@/lib/auth";
import { api } from "@/lib/api";
import { DemoStrip } from "./DemoStrip";
import { I } from "./icons";

const NAV = [
  { href: "/app", label: "Overview", icon: I.overview },
  { href: "/app/repositories", label: "Repositories", icon: I.repo },
  { href: "/app/pull-requests", label: "Pull Requests", icon: I.pr },
  { href: "/app/reviews", label: "AI Reviews", icon: I.spark },
  { href: "/app/history", label: "Review History", icon: I.history },
  { href: "/app/analytics", label: "Analytics", icon: I.chart },
  { href: "/app/settings", label: "Settings", icon: I.gear },
];

export function useTheme() {
  const [dark, setDark] = useState(true);
  useEffect(() => {
    const stored = window.localStorage.getItem("codescope.theme");
    const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const initial = stored ? stored === "dark" : prefersDark || true;
    setDark(initial);
    document.documentElement.classList.toggle("dark", initial);
  }, []);
  const toggle = () => {
    setDark((prev) => {
      const next = !prev;
      document.documentElement.classList.toggle("dark", next);
      try {
        window.localStorage.setItem("codescope.theme", next ? "dark" : "light");
      } catch {
        // ignore storage errors
      }
      return next;
    });
  };
  return { dark, toggle };
}

function CountBadge({ value }: { value: number }) {
  return (
    <span className="ml-auto min-w-6 rounded-full bg-zinc-100 px-1.5 py-0.5 text-center font-mono text-[11px] leading-4 text-zinc-500 dark:bg-white/[0.08] dark:text-zinc-400">
      {value}
    </span>
  );
}

function SidebarBody({
  collapsed,
  onNavigate,
}: {
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const pathname = usePathname();
  const { user, organizations, activeOrgId, setActiveOrgId, logout } = useAuth();
  const orgId = activeOrgId;

  const overview = useQuery({
    queryKey: ["overview", orgId],
    queryFn: () => api.overview(orgId as string),
    enabled: Boolean(orgId),
    staleTime: 60_000,
  });

  const counts: Record<string, number | undefined> = {
    "/app/repositories": overview.data?.repositories,
    "/app/pull-requests": overview.data?.open_pull_requests,
    "/app/reviews": overview.data?.reviews_completed,
    "/app/history": overview.data?.publications_published,
  };

  const isActive = (href: string) =>
    href === "/app"
      ? pathname === "/app"
      : pathname === href || pathname.startsWith(`${href}/`);

  const initials = (user?.display_name ?? "?")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("");

  return (
    <div className="flex h-full flex-col">
      <Link href="/app" className="flex items-center gap-2.5 px-2 py-1" onClick={onNavigate}>
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-zinc-900 text-[12px] font-bold text-white dark:bg-zinc-100 dark:text-zinc-900">
          C
        </span>
        {!collapsed ? <span className="text-sm font-semibold tracking-tight">CodeScope</span> : null}
      </Link>

      <div className="mt-4">
        {organizations.length > 1 ? (
          <label className="block px-1">
            {!collapsed ? (
              <span className="text-[11px] font-medium uppercase tracking-[0.08em] text-zinc-400 dark:text-zinc-500">
                Workspace
              </span>
            ) : null}
            <select
              value={activeOrgId ?? ""}
              onChange={(event) => setActiveOrgId(event.target.value)}
              className="mt-1.5 w-full rounded-md border border-zinc-200 bg-white px-2 py-1.5 text-[13px] text-zinc-800 dark:border-white/10 dark:bg-white/[0.03] dark:text-zinc-100"
              aria-label="Active organization"
              title={collapsed ? organizations.find((o) => o.id === activeOrgId)?.name : undefined}
            >
              {organizations.map((org) => (
                <option key={org.id} value={org.id}>
                  {org.name}
                </option>
              ))}
            </select>
          </label>
        ) : organizations.length === 1 ? (
          <p
            className={`truncate text-[13px] text-zinc-500 dark:text-zinc-400 ${collapsed ? "px-2 text-center" : "px-2.5"}`}
            title={organizations[0].name}
          >
            {collapsed ? (organizations[0].name[0]?.toUpperCase() ?? "W") : organizations[0].name}
          </p>
        ) : null}
      </div>

      <nav className="mt-5 flex flex-col gap-0.5" aria-label="Primary">
        {NAV.map((item) => {
          const Icon = item.icon;
          const active = isActive(item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={onNavigate}
              aria-current={active ? "page" : undefined}
              title={collapsed ? item.label : undefined}
              className={`flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-[13px] leading-5 transition ${
                collapsed ? "justify-center px-0" : ""
              } ${
                active
                  ? "bg-zinc-100 font-medium text-zinc-900 dark:bg-white/10 dark:text-zinc-50"
                  : "text-zinc-600 hover:bg-zinc-100/80 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-white/[0.04] dark:hover:text-zinc-100"
              }`}
            >
              <Icon />
              {!collapsed ? <span className="truncate">{item.label}</span> : null}
              {!collapsed && counts[item.href] != null ? <CountBadge value={counts[item.href] as number} /> : null}
            </Link>
          );
        })}
      </nav>

      <div className="mt-auto border-t border-zinc-100 pt-3 dark:border-white/10">
        {user ? (
          <div className={`flex items-center gap-2.5 px-2 py-1 ${collapsed ? "justify-center" : ""}`}>
            <span
              aria-hidden
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-zinc-200 text-[10px] font-semibold text-zinc-700 dark:bg-white/10 dark:text-zinc-200"
            >
              {initials}
            </span>
            {!collapsed ? (
              <div className="min-w-0 flex-1">
                <p className="truncate text-[13px] font-medium leading-4 text-zinc-800 dark:text-zinc-100">
                  {user.display_name}
                </p>
                <p className="truncate text-xs leading-4 text-zinc-400 dark:text-zinc-500">{user.email}</p>
              </div>
            ) : null}
            <button
              type="button"
              onClick={() => void logout()}
              title={collapsed ? "Sign out" : undefined}
              aria-label="Sign out"
              className="shrink-0 text-xs font-medium text-red-600 transition hover:text-red-700 dark:text-red-400 dark:hover:text-red-300"
            >
              {collapsed ? "↩" : "Sign out"}
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { expired } = useAuth();
  const { dark, toggle } = useTheme();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    try {
      setCollapsed(window.localStorage.getItem("codescope.sidebarCollapsed") === "1");
    } catch {
      // storage unavailable
    }
  }, []);

  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem("codescope.sidebarCollapsed", next ? "1" : "0");
      } catch {
        // ignore
      }
      return next;
    });
  };

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (expired && pathname && pathname.startsWith("/app")) {
      const next = encodeURIComponent(pathname);
      router.replace(`/login?reason=expired&next=${next}`);
    }
  }, [expired, pathname, router]);

  const sidebarWidth = collapsed ? "w-[64px]" : "w-[248px]";

  return (
    <div className="min-h-screen bg-zinc-50 text-zinc-900 dark:bg-ink-950 dark:text-zinc-100">
      <DemoStrip />
      <div className="flex w-full">
        {/* Desktop sidebar — persistent, left, collapsible */}
        <aside
          className={`sticky top-0 hidden h-screen shrink-0 flex-col border-r border-zinc-200 bg-white px-3 py-4 transition-[width] duration-200 dark:border-white/10 dark:bg-ink-900 md:flex ${sidebarWidth}`}
        >
          <SidebarBody collapsed={collapsed} />
          <button
            type="button"
            onClick={toggleCollapsed}
            aria-expanded={!collapsed}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            className={`mt-3 flex items-center gap-2 rounded-md px-2.5 py-1.5 text-xs font-medium text-zinc-500 transition hover:bg-zinc-100 hover:text-zinc-800 dark:text-zinc-400 dark:hover:bg-white/[0.04] dark:hover:text-zinc-100 ${collapsed ? "justify-center px-0" : ""}`}
          >
            {collapsed ? <I.expand /> : <I.collapse />}
            {!collapsed ? <span>{collapsed ? "Expand" : "Collapse"}</span> : null}
          </button>
          <button
            type="button"
            onClick={toggle}
            aria-pressed={dark}
            className={`mt-1 flex items-center gap-2 rounded-md px-2.5 py-1.5 text-xs font-medium text-zinc-500 transition hover:bg-zinc-100 hover:text-zinc-800 dark:text-zinc-400 dark:hover:bg-white/[0.04] dark:hover:text-zinc-100 ${collapsed ? "justify-center px-0" : ""}`}
          >
            {dark ? <I.sun /> : <I.moon />}
            {!collapsed ? <span>{dark ? "Light" : "Dark"} theme</span> : null}
          </button>
        </aside>

        <div className="min-w-0 flex-1">
          {/* Mobile top bar */}
          <header className="sticky top-0 z-20 border-b border-zinc-200 bg-white/90 backdrop-blur dark:border-white/10 dark:bg-ink-900/90 md:hidden">
            <div className="flex items-center justify-between px-4 py-3">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setMobileOpen(true)}
                  aria-label="Open navigation"
                  aria-expanded={mobileOpen}
                  className="rounded-md border border-zinc-200 p-1.5 dark:border-white/10"
                >
                  <I.menu />
                </button>
                <Link href="/app" className="flex items-center gap-2">
                  <span className="flex h-6 w-6 items-center justify-center rounded-md bg-zinc-900 text-[11px] font-bold text-white dark:bg-zinc-100 dark:text-zinc-900">
                    C
                  </span>
                  <span className="text-sm font-semibold tracking-tight">CodeScope</span>
                </Link>
              </div>
              <button
                type="button"
                onClick={toggle}
                aria-pressed={dark}
                aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}
                className="rounded-md border border-zinc-200 p-1.5 dark:border-white/10"
              >
                {dark ? <I.sun /> : <I.moon />}
              </button>
            </div>
          </header>

          {/* Mobile left drawer */}
          {mobileOpen ? (
            <div className="fixed inset-0 z-30 md:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
              <button
                type="button"
                aria-label="Close navigation"
                className="absolute inset-0 bg-black/50"
                onClick={() => setMobileOpen(false)}
              />
              <div className="absolute inset-y-0 left-0 w-[264px] border-r border-zinc-200 bg-white px-3 py-4 shadow-xl dark:border-white/10 dark:bg-ink-900">
                <div className="mb-3 flex items-center justify-between px-1">
                  <span className="text-sm font-semibold tracking-tight">CodeScope</span>
                  <button
                    type="button"
                    onClick={() => setMobileOpen(false)}
                    aria-label="Close navigation"
                    className="rounded-md border border-zinc-200 p-1.5 dark:border-white/10"
                  >
                    <I.x />
                  </button>
                </div>
                <SidebarBody collapsed={false} onNavigate={() => setMobileOpen(false)} />
                <button
                  type="button"
                  onClick={toggle}
                  aria-pressed={dark}
                  className="mt-4 flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-[13px] text-zinc-600 dark:text-zinc-300"
                >
                  {dark ? <I.sun /> : <I.moon />}
                  <span>{dark ? "Light" : "Dark"} theme</span>
                </button>
              </div>
            </div>
          ) : null}

          <main className="mx-auto w-full max-w-[1200px] px-4 py-6 sm:px-6 lg:px-8">{children}</main>
        </div>
      </div>
    </div>
  );
}

export { safeRedirect };
