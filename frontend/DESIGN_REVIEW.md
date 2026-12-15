# CodeScope frontend redesign review

Date: 2026-12-14. Starting commit: `8b29556`. No backend changes.
No new npm packages. Sign-in stays real (session cookie, server-side
organization membership). No fake authentication.

## What looks poor now

1. **Sign-in appears first.** `/` is the protected dashboard page
   (`src/app/(app)/page.tsx`). `RequireAuth` sends every new visitor
   to `/login`. The user sees no product explanation.
2. **Generic dashboard.** Eight identical stat cards, then one card
   list. Every page is the same card stack.
3. **Too much rounding and color.** `rounded-2xl` everywhere, pastel
   badge fills, a loud amber demo banner across the top.
4. **Light theme default.** Neutral light UI feels like an admin
   template, not a developer tool.
5. **Weak hierarchy.** Pull-request rows hide branch, commit, and
   review state unless read closely. The review page is a stack of
   identical cards.
6. **Navigation is thin.** Four items. No Pull Requests, Reviews,
   Activity, or Settings view.

## Components to redesign

- `AppShell` — sidebar, top bar, demo strip, theme control.
- `ui.tsx` — Card, PageHeader, badges, empty/error states.
- Dashboard page — stat cards become a compact activity overview.
- Repository and pull-request lists — become tables.
- Review detail page — findings become structured rows with a
  severity rail and a sticky publication panel.
- Login page — restyled to the new system; keeps real auth.
- `tailwind.config.ts` + `globals.css` — dark-first design tokens.

## Components to keep

- `src/lib/api.ts` — typed client, error mapping, CSRF handling.
- `src/lib/auth.tsx` — session logic (small change: redirect target).
- `src/lib/types.ts`.
- Finding content rendering (title, explanation, evidence, fix).
- Publication panel logic (shows the GitHub link only when the
  backend confirms a review).
- All page data states: loading, empty, error, retry, stale, 401, 403.
- `RequireAuth` guard logic (adds a `next` return path only).

## New information architecture

| Route | Who can open it | Content source |
| --- | --- | --- |
| `/` | Public | Static product introduction. One labeled example review (demo fixture text, marked as an example). Calls no data API. |
| `/login` | Public | Real email/password sign-in. After sign-in, opens `next` (validated relative path) or `/app`. |
| `/app` | Signed-in + org member | Overview: recent pull requests, one-line counts, pending/failed publication warnings. |
| `/app/repositories` | Signed-in + org member | Repository table with search, status filter, PR counts. |
| `/app/repositories/[id]/pull-requests` | Signed-in + org member | Pull-request table for one repository. |
| `/app/pull-requests` | Signed-in + org member | Recent pull requests across repositories (overview endpoint, labeled as recent). |
| `/app/pull-requests/[id]` | Signed-in + org member | Pull-request detail and review history. |
| `/app/reviews` | Signed-in + org member | Recent reviewed pull requests (overview recent PRs that have reviews). |
| `/app/reviews/[id]` | Signed-in + org member | Full AI review detail. Strongest screen. |
| `/app/activity` | Signed-in + org member | Publication attempts (existing publications endpoint). |
| `/app/settings` | Signed-in + org member | GitHub connection, account, and theme settings. |

Old paths (`/repositories`, `/github`, `/publications`, review and
pull-request detail paths) redirect to the new `/app/*` paths.

## When authentication is required

- `/` and `/login` are public. The landing page shows a product
  introduction and one clearly labeled example review. It loads
  no user data.
- Every `/app/*` page and every data API require a real backend
  session and an active organization membership. The browser can
  request a page; the backend decides. Forged organization IDs,
  repository IDs, and review IDs still return 401/403/404.
- "Connect GitHub" on the landing page goes to `/login` first,
  then to Settings, because the backend has no public GitHub
  App installation URL to offer. No fake success state is shown.

## Design system

- Dark first: zinc-950 background, zinc-900 panels, hairline
  `white/10` borders. Light theme stays available.
- Radius 6–8px. No large rounded cards. No gradients.
- System font stack. Mono font for commits, files, and code.
- One accent: blue. Status uses a small colored dot plus text,
  never pastel filled badges.
- Tables with hairline row dividers replace card grids.
- Keyboard hints (`⌘K` style text) only where a real action exists.
- Focus rings visible on every interactive element.

## Demo data honesty

The local preview keeps demo rows from
`backend/scripts/seed_demo_data.py`. The workspace shows a slim
one-line strip: “Local demo data — not real GitHub data.” The
landing example is labeled “Example review (demo data)”.
