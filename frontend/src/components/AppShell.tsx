"use client";

import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth";

const NAV = [
  { href: "/", label: "Dashboard" },
  { href: "/github", label: "GitHub connection" },
  { href: "/repositories", label: "Repositories" },
  { href: "/publications", label: "Publications" },
];

function useTheme() {
  const [dark, setDark] = useState(false);
  useEffect(() => {
    const stored = window.localStorage.getItem("codescope.theme");
    const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const initial = stored ? stored === "dark" : prefersDark;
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

export function DemoBanner() {
  return (
    <div
      role="status"
      className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-center text-xs font-medium text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/40 dark:text-amber-200"
    >
      Local preview with demo fixture data — not real GitHub data. Real backend APIs are used;
      rows were seeded locally (backend/scripts/seed_demo_data.py).
    </div>
  );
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
    if (expired && pathname !== "/login") {
      router.replace("/login?reason=expired");
    }
  }, [expired, pathname, router]);

  const isActive = (href: string) =>
    href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);

  const navLinks = (
    <>
      {NAV.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          aria-current={isActive(item.href) ? "page" : undefined}
          className={`rounded-lg px-3 py-2 text-sm transition ${
            isActive(item.href)
              ? "bg-neutral-900 font-medium text-white dark:bg-white dark:text-neutral-900"
              : "text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900 dark:text-neutral-300 dark:hover:bg-neutral-800 dark:hover:text-white"
          }`}
        >
          {item.label}
        </Link>
      ))}
    </>
  );

  return (
    <div className="min-h-screen bg-neutral-50 text-neutral-900 dark:bg-neutral-950 dark:text-neutral-100">
      <DemoBanner />
      <div className="mx-auto flex max-w-7xl">
        {/* Desktop sidebar */}
        <aside className="sticky top-0 hidden h-screen w-64 shrink-0 flex-col border-r border-neutral-200 bg-white px-4 py-6 dark:border-neutral-800 dark:bg-neutral-900 md:flex">
          <Link href="/" className="px-2 text-lg font-semibold tracking-tight">
            CodeScope
            <span className="ml-2 rounded-full bg-neutral-100 px-2 py-0.5 text-xs font-medium text-neutral-500 dark:bg-neutral-800 dark:text-neutral-400">
              AI review
            </span>
          </Link>

          {organizations.length > 1 ? (
            <label className="mt-6 block px-2 text-xs font-medium uppercase tracking-wide text-neutral-400">
              Organization
              <select
                value={activeOrgId ?? ""}
                onChange={(event) => setActiveOrgId(event.target.value)}
                className="mt-2 w-full rounded-lg border border-neutral-200 bg-white px-2 py-2 text-sm normal-case tracking-normal dark:border-neutral-700 dark:bg-neutral-800"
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
            <p className="mt-6 px-2 text-sm text-neutral-500 dark:text-neutral-400">
              {organizations[0].name}
            </p>
          ) : null}

          <nav className="mt-6 flex flex-col gap-1" aria-label="Primary">
            {navLinks}
          </nav>

          <div className="mt-auto space-y-3 px-2">
            <button
              type="button"
              onClick={toggle}
              aria-pressed={dark}
              className="w-full rounded-lg border border-neutral-200 px-3 py-2 text-left text-sm text-neutral-600 transition hover:bg-neutral-50 dark:border-neutral-700 dark:text-neutral-300 dark:hover:bg-neutral-800"
            >
              Theme: {dark ? "Dark" : "Light"} — switch
            </button>
            {user ? (
              <div>
                <p className="truncate text-sm font-medium">{user.display_name}</p>
                <p className="truncate text-xs text-neutral-500 dark:text-neutral-400">{user.email}</p>
                <button
                  type="button"
                  onClick={() => void logout()}
                  className="mt-2 text-sm font-medium text-red-600 hover:underline dark:text-red-400"
                >
                  Sign out
                </button>
              </div>
            ) : null}
          </div>
        </aside>

        <div className="min-w-0 flex-1">
          {/* Mobile top bar */}
          <header className="sticky top-0 z-10 border-b border-neutral-200 bg-white/90 backdrop-blur dark:border-neutral-800 dark:bg-neutral-900/90 md:hidden">
            <div className="flex items-center justify-between px-4 py-3">
              <Link href="/" className="text-base font-semibold tracking-tight">
                CodeScope
              </Link>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={toggle}
                  aria-pressed={dark}
                  className="rounded-full border border-neutral-200 px-3 py-1.5 text-xs font-medium dark:border-neutral-700"
                >
                  {dark ? "Light" : "Dark"}
                </button>
                <button
                  type="button"
                  onClick={() => setMobileOpen((open) => !open)}
                  aria-expanded={mobileOpen}
                  aria-label="Toggle navigation"
                  className="rounded-full border border-neutral-200 px-3 py-1.5 text-xs font-medium dark:border-neutral-700"
                >
                  Menu
                </button>
              </div>
            </div>
            {mobileOpen ? (
              <nav className="flex flex-col gap-1 px-4 pb-4" aria-label="Mobile">
                {organizations.length > 0 ? (
                  <select
                    value={activeOrgId ?? ""}
                    onChange={(event) => setActiveOrgId(event.target.value)}
                    className="mb-2 rounded-lg border border-neutral-200 bg-white px-2 py-2 text-sm dark:border-neutral-700 dark:bg-neutral-800"
                    aria-label="Active organization"
                  >
                    {organizations.map((org) => (
                      <option key={org.id} value={org.id}>
                        {org.name}
                      </option>
                    ))}
                  </select>
                ) : null}
                {navLinks}
                {user ? (
                  <button
                    type="button"
                    onClick={() => void logout()}
                    className="mt-2 rounded-lg px-3 py-2 text-left text-sm font-medium text-red-600 dark:text-red-400"
                  >
                    Sign out ({user.email})
                  </button>
                ) : null}
              </nav>
            ) : null}
          </header>

          <main className="px-4 py-8 sm:px-6 lg:px-10">{children}</main>
        </div>
      </div>
    </div>
  );
}
