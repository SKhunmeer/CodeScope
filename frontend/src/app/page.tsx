import Link from "next/link";
import { DemoStrip } from "@/components/DemoStrip";
import { SeverityBadge } from "@/components/ui";

const steps = [
  {
    n: "01",
    title: "Install the GitHub App",
    body: "Choose the repositories CodeScope may read. Pull-request events arrive through GitHub webhooks.",
  },
  {
    n: "02",
    title: "CodeScope reviews the diff",
    body: "Changed files are stored, a bounded diff goes to the configured AI provider, and structured findings are saved.",
  },
  {
    n: "03",
    title: "Publish with confirmation",
    body: "Reviews publish to GitHub through the backend worker. State shows pending, published, partially published, or failed — never a guess.",
  },
];

const capabilities = [
  ["Pull requests", "Branch, head commit, draft and merged state, file sync state."],
  ["AI reviews", "Summary, provider and model, prompt version, files reviewed and skipped."],
  ["Findings", "Severity, category, file and line range, evidence, suggested fix, confidence."],
  ["Publications", "Attempt count, retry time, failure reason, and the confirmed GitHub review link."],
] as const;

function StatusDot({ label, dot }: { label: string; dot: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-300">
      <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${dot}`} />
      {label}
    </span>
  );
}

function HeroReviewCard() {
  return (
    <div className="overflow-hidden rounded-xl border border-white/10 bg-zinc-950/80 shadow-[0_24px_80px_-24px_rgba(0,0,0,0.8)] ring-1 ring-black/40 backdrop-blur">
      {/* Window chrome */}
      <div className="flex items-center gap-2 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2.5">
        <span aria-hidden className="h-2.5 w-2.5 rounded-full bg-zinc-700" />
        <span aria-hidden className="h-2.5 w-2.5 rounded-full bg-zinc-700" />
        <span aria-hidden className="h-2.5 w-2.5 rounded-full bg-zinc-700" />
        <span className="ml-2 font-mono text-[11px] text-zinc-500">codescope · AI review</span>
        <span className="ml-auto rounded border border-white/10 px-1.5 py-0.5 font-mono text-[10px] text-zinc-400">demo data</span>
      </div>

      <div className="px-4 py-4 sm:px-5">
        <p className="text-sm font-medium text-zinc-100">
          PR #42 · Add user search endpoint with filtering
        </p>
        <p className="mt-1 text-xs text-zinc-500">
          acme-demo-org/widgets · <span className="font-mono">feat/user-search → main</span> ·{" "}
          <span className="font-mono">a1b2c3d</span>
        </p>

        <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <StatusDot label="completed" dot="bg-emerald-500" />
          <StatusDot label="partially published" dot="bg-amber-500" />
          <span className="text-xs text-zinc-500">on current head · 4 findings</span>
        </div>

        <p className="mt-3.5 text-sm leading-relaxed text-zinc-300">
          The search endpoint works, but user input is built into the SQL query. Fix the injection
          risk before merging.
        </p>

        <div className="mt-4 space-y-3">
          <div className="rounded-md border border-white/[0.07] bg-white/[0.02] px-3.5 py-3">
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
              <SeverityBadge severity="critical" />
              <span className="text-[13px] font-medium text-zinc-100">SQL injection via f-string query</span>
            </div>
            <p className="mt-1 font-mono text-[11px] text-zinc-500">
              src/users/search.py<span className="text-blue-400">:12–14</span>
            </p>
            <pre className="mt-2 overflow-x-auto rounded border border-white/[0.06] bg-black/50 px-2.5 py-1.5 font-mono text-[11px] leading-relaxed text-zinc-300">
              {`query = f"SELECT * FROM users WHERE name = '{q}'"`}
            </pre>
          </div>

          <div className="rounded-md border border-white/[0.07] bg-white/[0.02] px-3.5 py-3">
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
              <SeverityBadge severity="high" />
              <span className="text-[13px] font-medium text-zinc-100">Missing q parameter is not handled</span>
              <span className="ml-auto text-[11px] text-zinc-500">confidence 88%</span>
            </div>
            <p className="mt-1 font-mono text-[11px] text-zinc-500">
              src/users/routes.py<span className="text-blue-400">:18</span>
            </p>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.06] pt-3 text-xs text-zinc-500">
          <span>2 files reviewed · 1 skipped</span>
          <span className="text-zinc-400">Evidence · suggested fix · line range on every finding</span>
        </div>
      </div>
    </div>
  );
}

export default function LandingPage() {
  return (
    <div className="min-h-screen bg-zinc-50 text-zinc-900 dark:bg-ink-950 dark:text-zinc-100">
      <DemoStrip />

      {/* ---------- Hero (always dark, split) ---------- */}
      <div className="relative overflow-hidden bg-[#0a0a0b] text-zinc-100">
        <div aria-hidden className="hero-grid pointer-events-none absolute inset-0" />
        <div
          aria-hidden
          className="pointer-events-none absolute -top-40 left-1/2 h-96 w-[720px] -translate-x-1/2 rounded-full bg-blue-600/15 blur-[120px]"
        />

        <header className="relative mx-auto flex w-full max-w-[1200px] items-center justify-between px-4 py-4 sm:px-6">
          <span className="flex items-center gap-2">
            <span className="flex h-6 w-6 items-center justify-center rounded-md bg-zinc-100 text-[11px] font-bold text-zinc-900">
              C
            </span>
            <span className="text-sm font-semibold tracking-tight">CodeScope</span>
          </span>
          <nav className="flex items-center gap-1.5" aria-label="Product">
            <Link href="/login?next=/app/settings" className="rounded-md px-3 py-1.5 text-sm text-zinc-400 transition hover:text-white">
              Connect GitHub
            </Link>
            <Link href="/login?next=/app" className="rounded-md bg-zinc-100 px-3.5 py-1.5 text-sm font-medium text-zinc-900 transition hover:bg-white">
              Enter workspace
            </Link>
          </nav>
        </header>

        <main className="relative mx-auto w-full max-w-[1200px] px-4 sm:px-6">
          <section className="grid items-center gap-10 pb-14 pt-10 sm:pt-14 lg:grid-cols-[1fr_1.05fr] lg:gap-14 lg:pb-20">
            <div>
              <p className="fade-up inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.04] px-3 py-1 text-[11px] font-medium uppercase tracking-[0.1em] text-zinc-400">
                <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                AI code review for GitHub
              </p>
              <h1 className="fade-up fade-up-1 mt-5 text-4xl font-semibold leading-[1.08] tracking-tight sm:text-5xl">
                Review pull requests with evidence, not noise.
              </h1>
              <p className="fade-up fade-up-2 mt-5 max-w-lg text-base leading-relaxed text-zinc-400">
                CodeScope reads changed files from GitHub, runs a structured AI review, and stores
                every finding with its file, line range, evidence, and suggested fix. You see what
                was reviewed, what was skipped, and what GitHub confirmed.
              </p>
              <div className="fade-up fade-up-3 mt-7 flex flex-wrap gap-2.5">
                <Link href="/login?next=/app" className="rounded-md bg-zinc-100 px-4 py-2 text-sm font-medium text-zinc-900 transition hover:bg-white">
                  Open the workspace
                </Link>
                <Link href="/login?next=/app/settings" className="rounded-md border border-white/15 px-4 py-2 text-sm font-medium text-zinc-200 transition hover:bg-white/[0.05]">
                  Connect GitHub
                </Link>
              </div>
              <p className="fade-up fade-up-4 mt-4 text-xs text-zinc-500">
                Sign-in is required only for the workspace. This overview stays public.
              </p>

              <dl className="mt-9 grid grid-cols-3 gap-4 border-t border-white/[0.07] pt-6">
                {[
                  ["Findings", "severity · file · line"],
                  ["Evidence", "code quote per finding"],
                  ["Publish state", "confirmed by GitHub"],
                ].map(([k, v]) => (
                  <div key={k}>
                    <dt className="text-xs font-medium uppercase tracking-[0.08em] text-zinc-500">{k}</dt>
                    <dd className="mt-1 text-[13px] text-zinc-300">{v}</dd>
                  </div>
                ))}
              </dl>
            </div>

            <div className="fade-up fade-up-2 relative min-w-0">
              <div aria-hidden className="absolute -inset-6 rounded-3xl bg-blue-500/[0.07] blur-2xl" />
              <div className="relative">
                <HeroReviewCard />
              </div>
              <p className="relative mt-3 text-center text-xs text-zinc-500">
                Example review card — demo data, not real GitHub data. Inside the workspace, every
                row comes from the backend for your organization.
              </p>
            </div>
          </section>
        </main>
      </div>

      {/* ---------- Below the fold (theme-aware) ---------- */}
      <main className="mx-auto w-full max-w-[1200px] px-4 sm:px-6">
        <section aria-labelledby="how-heading" className="py-12">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="how-heading" className="text-lg font-semibold tracking-tight">
              How it works
            </h2>
            <span className="text-xs text-zinc-400 dark:text-zinc-500">Install → review → publish</span>
          </div>
          <div className="mt-6 grid gap-px overflow-hidden rounded-xl border border-zinc-200 bg-zinc-200 dark:border-white/10 dark:bg-white/[0.06] sm:grid-cols-3">
            {steps.map((step) => (
              <div key={step.n} className="bg-white p-5 dark:bg-ink-900">
                <p className="font-mono text-xs text-zinc-400 dark:text-zinc-500">{step.n}</p>
                <h3 className="mt-2.5 text-sm font-medium">{step.title}</h3>
                <p className="mt-1.5 text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">{step.body}</p>
              </div>
            ))}
          </div>
        </section>

        <section aria-labelledby="cap-heading" className="border-t border-zinc-200 py-12 dark:border-white/10">
          <h2 id="cap-heading" className="text-lg font-semibold tracking-tight">
            What the workspace shows
          </h2>
          <p className="mt-1.5 max-w-2xl text-sm leading-relaxed text-zinc-500 dark:text-zinc-400">
            One home for repositories, pull requests, AI reviews, publication history, and
            analytics — all backed by the same backend.
          </p>
          <dl className="mt-6 grid gap-x-8 gap-y-6 sm:grid-cols-2">
            {capabilities.map(([term, def]) => (
              <div key={term} className="border-l-2 border-zinc-900 pl-4 dark:border-zinc-100">
                <dt className="text-sm font-medium">{term}</dt>
                <dd className="mt-1 text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">{def}</dd>
              </div>
            ))}
          </dl>
        </section>

        <section className="border-t border-zinc-200 py-12 dark:border-white/10">
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-zinc-200 bg-white px-5 py-5 dark:border-white/10 dark:bg-ink-900 sm:px-6">
            <div>
              <h2 className="text-base font-semibold tracking-tight">See your own reviews</h2>
              <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
                Connect GitHub, then open the workspace. Sign-in protects your organization data.
              </p>
            </div>
            <div className="flex flex-wrap gap-2.5">
              <Link href="/login?next=/app" className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-white">
                Open the workspace
              </Link>
              <Link href="/login?next=/app/settings" className="rounded-md border border-zinc-300 px-4 py-2 text-sm font-medium text-zinc-800 transition hover:bg-zinc-50 dark:border-white/15 dark:text-zinc-100 dark:hover:bg-white/[0.04]">
                Connect GitHub
              </Link>
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-zinc-200 dark:border-white/10">
        <div className="mx-auto flex w-full max-w-[1200px] flex-wrap items-center justify-between gap-3 px-4 py-5 text-xs text-zinc-400 dark:text-zinc-500 sm:px-6">
          <span>CodeScope — GitHub AI code review</span>
          <span>
            <Link href="/login?next=/app" className="font-medium text-zinc-600 hover:text-zinc-900 dark:text-zinc-300 dark:hover:text-white">
              Enter workspace
            </Link>
            {" · "}
            <Link href="/login?next=/app/settings" className="font-medium text-zinc-600 hover:text-zinc-900 dark:text-zinc-300 dark:hover:text-white">
              Connect GitHub
            </Link>
          </span>
        </div>
      </footer>
    </div>
  );
}
