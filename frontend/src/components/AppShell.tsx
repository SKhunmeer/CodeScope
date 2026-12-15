"use client";

import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { safeRedirect, useAuth } from "@/lib/auth";
import { DemoStrip } from "./DemoStrip";

const NAV = [
  { href: "/app", label: "Overview" },
  { href: "/app/repositories", label: "Repositories" },
  { href: "/app/pull-requests", label: "Pull Requests" },
  { href: "/app/reviews", label: "Reviews" },
  { href: "/app/activity", label: "Activity" },
  { href: "/app/settings", label: "Settings" },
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

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { user, organizations, activeOrgId, setActiveOrgId, logout, expired } = useAuth();
  const { dark, toggle } = useTheme();
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (expired && pathname && pathname.startsWith("/app")) {
      const next = encodeURIComponent(pathname);
      router.replace(`/login?reason=expired&next=${next}`);
    }
  }, [expired, pathname, router]);

  const isActive = (href: string) =>
    href === "/app"
      ? pathname === "/app"
      : pathname === href || pathname.startsWith(`${href}/`);

  const navLinks = (onNavigate?: () => void) => (
    <>
      {NAV.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          onClick={onNavigate}
          aria-current={isActive(item.href) ? "page" : undefined}
          className={`rounded-md px-2.5 py-1.5 text-[13px] leading-5 transition ${
            isActive(item.href)
              ? "bg-zinc-100 font-medium text-zinc-900 dark:bg-white/10 dark:text-zinc-50"
              : "text-zinc-600 hover:bg-zinc-100/80 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-white/[0.04] dark:hover:text-zinc-100"
          }`}
        >
          {item.label}
        </Link>
      ))}
    </>
  );

  const orgControl = (
    <>
      {organizations.length > 1 ? (
        <label className="block">
          <span className="text-[11px] font-medium uppercase tracking-[0.08em] text-zinc-400 dark:text-zinc-500">
            Workspace
          </span>
          <select
            value={activeOrgId ?? ""}
            onChange={(event) => setActiveOrgId(event.target.value)}
            className="mt-1.5 w-full rounded-md border border-zinc-200 bg-white px-2 py-1.5 text-[13px] text-zinc-800 dark:border-white/10 dark:bg-white/[0.03] dark:text-zinc-100"
            aria-label="Active organization"
          >
            {organizations.map((org) => (
              <option key={org.id} value={org.id}>
                {org.name}
              </option>
            ))}
          </select>
        </label>
      ) : organizations.length === 1 ? (
        <p className="truncate px-2.5 text-[13px] text-zinc-500 dark:text-zinc-400">
          {organizations[0].name}
        </p>
      ) : null}
    </>
  );

  return (
    <div className="min-h-screen bg-zinc-50 text-zinc-900 dark:bg-ink-950 dark:text-zinc-100">
      <DemoStrip />
      <div className="mx-auto flex w-full max-w-[1400px]">
        {/* Desktop sidebar */}
        <aside className="sticky top-0 hidden h-screen w-[240px] shrink-0 flex-col border-r border-zinc-200 bg-white px-3 py-4 dark:border-white/10 dark:bg-ink-900 md:flex">
          <Link href="/app" className="flex items-center gap-2 px-2 py-1">
            <span className="flex h-6 w-6 items-center justify-center rounded-md bg-zinc-900 text-[11px] font-bold text-white dark:bg-zinc-100 dark:text-zinc-900">
              C
            </span>
            <span className="text-sm font-semibold tracking-tight">CodeScope</span>
          </Link>

          <div className="mt-4 px-1">{orgControl}</div>

          <nav className="mt-5 flex flex-col gap-0.5" aria-label="Primary">
            {navLinks()}
          </nav>

          <div className="mt-auto space-y-3 border-t border-zinc-100 px-1 pt-3 dark:border-white/10">
            <button
              type="button"
              onClick={toggle}
              aria-pressed={dark}
              className="flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-[13px] text-zinc-600 transition hover:bg-zinc-100 dark:text-zinc-400 dark:hover:bg-white/[0.04] dark:hover:text-zinc-100"
            >
              <span>Theme</span>
              <span className="text-xs text-zinc-400 dark:text-zinc-500">{dark ? "Dark" : "Light"}</span>
            </button>
            {user ? (
              <div className="px-2.5">
                <p className="truncate text-[13px] font-medium text-zinc-800 dark:text-zinc-100">
                  {user.display_name}
                </p>
                <p className="truncate text-xs text-zinc-400 dark:text-zinc-500">{user.email}</p>
                <button
                  type="button"
                  onClick={() => void logout()}
                  className="mt-1.5 text-[13px] font-medium text-red-600 transition hover:text-red-700 dark:text-red-400 dark:hover:text-red-300"
                >
                  Sign out
                </button>
              </div>
            ) : null}
          </div>
        </aside>

        <div className="min-w-0 flex-1">
          {/* Mobile top bar */}
          <header className="sticky top-0 z-10 border-b border-zinc-200 bg-white/90 backdrop-blur dark:border-white/10 dark:bg-ink-900/90 md:hidden">
            <div className="flex items-center justify-between px-4 py-3">
              <Link href="/app" className="flex items-center gap-2">
                <span className="flex h-6 w-6 items-center justify-center rounded-md bg-zinc-900 text-[11px] font-bold text-white dark:bg-zinc-100 dark:text-zinc-900">
                  C
                </span>
                <span className="text-sm font-semibold tracking-tight">CodeScope</span>
              </Link>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={toggle}
                  aria-pressed={dark}
                  className="rounded-md border border-zinc-200 px-2.5 py-1.5 text-xs font-medium dark:border-white/10"
                >
                  {dark ? "Light" : "Dark"}
                </button>
                <button
                  type="button"
                  onClick={() => setMobileOpen((open) => !open)}
                  aria-expanded={mobileOpen}
                  aria-label="Toggle navigation"
                  className="rounded-md border border-zinc-200 px-2.5 py-1.5 text-xs font-medium dark:border-white/10"
                >
                  Menu
                </button>
              </div>
            </div>
            {mobileOpen ? (
              <nav className="flex flex-col gap-1 px-4 pb-4" aria-label="Mobile">
                <div className="mb-2">{orgControl}</div>
                {navLinks(() => setMobileOpen(false))}
                {user ? (
                  <button
                    type="button"
                    onClick={() => void logout()}
                    className="mt-2 rounded-md px-2.5 py-1.5 text-left text-[13px] font-medium text-red-600 dark:text-red-400"
                  >
                    Sign out ({user.email})
                  </button>
                ) : null}
              </nav>
            ) : null}
          </header>

          <main className="mx-auto w-full max-w-[1100px] px-4 py-6 sm:px-6 lg:px-8">{children}</main>
        </div>
      </div>
    </div>
  );
}

export { safeRedirect };
