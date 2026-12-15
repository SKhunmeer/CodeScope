import Link from "next/link";
import { DemoStrip } from "@/components/DemoStrip";
import { SeverityBadge } from "@/components/ui";

const steps = [
  {
    n: "01",
    title: "Install the GitHub App",
    body: "Choose the repositories CodeScope may read. CodeScope receives pull-request events through GitHub webhooks.",
  },
  {
    n: "02",
    title: "CodeScope reviews each pull request",
    body: "The backend stores the changed files, sends a bounded diff to the configured AI provider, and saves structured findings.",
  },
  {
    n: "03",
    title: "Publish with confirmation",
    body: "Reviews publish to GitHub only through the backend worker. Landing, Review History, and Analytics always show the confirmed state — never a guess.",
  },
];

const capabilities = [
  ["Pull requests", "Branch, head commit, draft and merged state, file sync state."],
  ["AI reviews", "Summary, provider and model, prompt version, files reviewed and skipped."],
  ["Findings", "Severity, category, file and line range, evidence, suggested fix, confidence."],
  ["Publications", "Attempt count, retry time, failure reason, and the confirmed GitHub review link."],
] as const;

export default function LandingPage() {
  return (
    <div className="min-h-screen bg-white text-zinc-900 dark:bg-ink-950 dark:text-zinc-100">
      <DemoStrip />
      <header className="mx-auto flex w-full max-w-[1100px] items-center justify-between px-4 py-4 sm:px-6">
        <span className="flex items-center gap-2">
          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-zinc-900 text-[11px] font-bold text-white dark:bg-zinc-100 dark:text-zinc-900">
            C
          </span>
          <span className="text-sm font-semibold tracking-tight">CodeScope</span>
        </span>
        <nav className="flex items-center gap-2" aria-label="Product">
          <Link
            href="/login?next=/app/settings"
            className="rounded-md px-3 py-1.5 text-sm text-zinc-600 transition hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
          >
            Connect GitHub
          </Link>
          <Link
            href="/login?next=/app"
            className="rounded-md bg-zinc-900 px-3.5 py-1.5 text-sm font-medium text-white transition hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-white"
          >
            Enter workspace
          </Link>
        </nav>
      </header>

      <main className="mx-auto w-full max-w-[1100px] px-4 sm:px-6">
        <section className="pb-10 pt-10 sm:pt-16">
          <p className="text-xs font-medium uppercase tracking-[0.08em] text-blue-600 dark:text-blue-400">
            AI code review for GitHub pull requests
          </p>
          <h1 className="mt-3 max-w-2xl text-3xl font-semibold leading-tight tracking-tight sm:text-4xl">
            Review pull requests with evidence, not noise.
          </h1>
          <p className="mt-4 max-w-2xl text-base leading-relaxed text-zinc-600 dark:text-zinc-400">
            CodeScope reads changed files from GitHub, runs a structured AI review, and stores
            every finding with its file, line range, evidence, and suggested fix. You see exactly
            what was reviewed, what was skipped, and what GitHub confirmed.
          </p>
          <div className="mt-6 flex flex-wrap gap-2.5">
            <Link
              href="/login?next=/app"
              className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-zinc-700 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-white"
            >
              Open the workspace
            </Link>
            <Link
              href="/login?next=/app/settings"
              className="rounded-md border border-zinc-300 px-4 py-2 text-sm font-medium text-zinc-800 transition hover:bg-zinc-50 dark:border-white/15 dark:text-zinc-100 dark:hover:bg-white/[0.04]"
            >
              Connect GitHub
            </Link>
          </div>
          <p className="mt-3 text-xs text-zinc-400 dark:text-zinc-500">
            Sign-in is required only for the workspace. The product overview stays public.
          </p>
        </section>

        <section aria-labelledby="how-heading" className="border-t border-zinc-200 py-10 dark:border-white/10">
          <h2 id="how-heading" className="text-sm font-semibold tracking-tight">
            How it works
          </h2>
          <div className="mt-5 grid gap-6 sm:grid-cols-3">
            {steps.map((step) => (
              <div key={step.n}>
                <p className="font-mono text-xs text-zinc-400">{step.n}</p>
                <h3 className="mt-2 text-sm font-medium">{step.title}</h3>
                <p className="mt-1.5 text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">{step.body}</p>
              </div>
            ))}
          </div>
        </section>

        <section
          aria-labelledby="example-heading"
          className="border-t border-zinc-200 py-10 dark:border-white/10"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="example-heading" className="text-sm font-semibold tracking-tight">
              One review, structured
            </h2>
            <span className="text-xs text-zinc-400 dark:text-zinc-500">
              Example review — demo data, not real GitHub data
            </span>
          </div>

          <div className="mt-5 overflow-hidden rounded-lg border border-zinc-200 dark:border-white/10">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-zinc-200 bg-zinc-50 px-4 py-3 dark:border-white/10 dark:bg-white/[0.02]">
              <span className="text-sm font-medium">PR #42 · Add user search endpoint with filtering</span>
              <span className="font-mono text-xs text-zinc-500 dark:text-zinc-400">a1b2c3d</span>
              <span className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-600 dark:text-zinc-300">
                <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                partially published
              </span>
            </div>
            <div className="px-4 py-4">
              <p className="text-sm leading-relaxed text-zinc-700 dark:text-zinc-300">
                The search endpoint works, but the SQL query builds user input into the statement.
                Fix the injection risk before merging. One finding could not be posted inline and
                falls back to the summary.
              </p>
              <div className="mt-4 divide-y divide-zinc-100 dark:divide-white/[0.06]">
                <div className="flex flex-wrap items-center gap-2 py-3 first:pt-0">
                  <SeverityBadge severity="critical" />
                  <span className="text-sm font-medium">SQL injection via f-string query</span>
                  <span className="font-mono text-xs text-zinc-500 dark:text-zinc-400">
                    src/users/search.py:12–14
                  </span>
                  <span className="ml-auto text-xs text-zinc-400">confidence 96%</span>
                </div>
                <div className="flex flex-wrap items-center gap-2 py-3">
                  <SeverityBadge severity="high" />
                  <span className="text-sm font-medium">Missing q parameter is not handled explicitly</span>
                  <span className="font-mono text-xs text-zinc-500 dark:text-zinc-400">
                    src/users/routes.py:18
                  </span>
                  <span className="ml-auto text-xs text-zinc-400">confidence 88%</span>
                </div>
                <div className="flex flex-wrap items-center gap-2 py-3 last:pb-0">
                  <SeverityBadge severity="medium" />
                  <span className="text-sm font-medium">Leading wildcard LIKE prevents index use</span>
                  <span className="font-mono text-xs text-zinc-500 dark:text-zinc-400">
                    src/users/search.py:20–24
                  </span>
                  <span className="ml-auto text-xs text-zinc-400">summary only</span>
                </div>
              </div>
            </div>
          </div>
          <p className="mt-3 text-xs leading-relaxed text-zinc-400 dark:text-zinc-500">
            This example uses the local demo seed so you can see the layout before sign-in. Inside
            the workspace, every row comes from the backend for your organization.
          </p>
        </section>

        <section aria-labelledby="cap-heading" className="border-t border-zinc-200 py-10 dark:border-white/10">
          <h2 id="cap-heading" className="text-sm font-semibold tracking-tight">
            What the workspace shows
          </h2>
          <dl className="mt-5 grid gap-x-8 gap-y-5 sm:grid-cols-2">
            {capabilities.map(([term, def]) => (
              <div key={term}>
                <dt className="text-sm font-medium">{term}</dt>
                <dd className="mt-1 text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">{def}</dd>
              </div>
            ))}
          </dl>
        </section>
      </main>

      <footer className="border-t border-zinc-200 dark:border-white/10">
        <div className="mx-auto flex w-full max-w-[1100px] flex-wrap items-center justify-between gap-3 px-4 py-5 text-xs text-zinc-400 dark:text-zinc-500 sm:px-6">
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
