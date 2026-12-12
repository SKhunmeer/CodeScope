# GitHub App authentication

CodeScope talks to GitHub as a **GitHub App**, not with a personal access
token (PAT). A PAT belongs to one person and carries that person's rights.
An App token belongs to one installation (one account that installed the
App) and carries only the permissions the App was granted. Dashboard user
login is separate from this and is not part of this document.

## How it works

1. The app signs a short-lived JWT (JSON Web Token) with the App private
   key. The token uses RS256 (RSA signature). `iss` is the numeric App ID.
   It expires in 9 minutes. GitHub allows at most 10 minutes.
2. The app sends that JWT to
   `POST /app/installations/{id}/access_tokens`.
   GitHub returns an installation access token.
3. The app sends that token as `Authorization: Bearer <token>` on later
   GitHub API calls. GitHub installation tokens last about 1 hour.
4. Tokens are cached in Redis (see below). The app calls GitHub again
   only when the cached token is missing or close to expiry.

Errors are typed so callers can react without reading HTTP status codes:

- `GitHubAppConfigError` — bad or missing settings (permanent)
- `GitHubAuthError` — GitHub rejected the JWT or token (401/403, permanent)
- `GitHubInstallationNotFoundError` — no such installation (404, permanent)
- `GitHubRateLimitError` — rate limit hit (429, or 403 with zero remaining)
- `GitHubTransientError` — network error, timeout, or 5xx (safe to retry)

Only transient errors are retried: at most 2 retries, with a short pause
between tries (1s, then 2s).

Private keys, JWTs, and installation tokens are never written to logs.

## Redis token cache

File: `backend/src/codescope/integrations/github_app/cache.py`

- Key per installation: `codescope:ghapp:inst_token:{installation_id}`.
  Tokens for different installations can never mix.
- The Redis TTL (time to live, how long Redis keeps the entry) is the
  token lifetime minus a 120-second safety margin. The entry always
  disappears before the token itself expires.
- Malformed or expired entries are deleted and treated as a miss.
- If Redis is down on a read, the app asks GitHub for a fresh token. If
  Redis is down on a write, the app still returns the fresh token. A Redis
  outage never produces a made-up or invalid credential.
- If many requests ask at the same time, only one refresh runs per
  installation in this process. The others wait for it. The wait stops
  after 60 seconds, so a stuck refresh cannot block callers forever.
  This sharing works inside one process. Across several processes it is
  best-effort: each may refresh once, and the last write wins.

## Create a GitHub App

1. Open GitHub → Settings → Developer settings → GitHub Apps →
   **New GitHub App** (for a personal account) or your organisation's
   settings.
2. Set a name, a homepage URL, and a webhook URL. Webhook handling is a
   later task; you may leave the webhook secret empty for now.
3. Under **Permissions**, grant only what CodeScope needs. For later
   milestones that is typically: Contents (read), Pull requests
   (read/write), Metadata (read). Token minting itself needs no extra
   permission.
4. Under **Where can this GitHub App be installed?**, choose "Only on
   this account" while developing.
5. Create the App. Note the numeric **App ID** on the App settings page.
6. Under **Private keys**, click **Generate a private key**. GitHub
   downloads a `.pem` file once. Keep it secret. Never commit it.

## Environment variables

Set these in your local `.env` (never commit `.env`). See `.env.example`
for the template.

| Variable | Meaning |
|---|---|
| `GITHUB_APP_ID` | Numeric App ID from the App settings page |
| `GITHUB_APP_PRIVATE_KEY` | PEM private key. In `.env`, write it on one line with `\n` escapes, or as a quoted multi-line value |
| `GITHUB_API_BASE_URL` | Optional. Default `https://api.github.com` |
| `GITHUB_API_VERSION` | Optional. Default `2022-11-28` |

All GitHub settings are optional at startup. Without them the app starts
normally (health endpoints work). The token service raises
`GitHubAppConfigError` only when a caller actually asks for a token.

## Local use

1. Install the App on the test account or repository.
2. Note the installation ID from the install URL
   (`.../installations/<id>/...`).
3. Put the App ID and private key in `.env` as above.
4. Call `get_github_app_token_service().get_installation_access_token(id)`
   from app code. In tests, use generated keys and mocked HTTP instead;
   never use real credentials in tests.

## Security notes

- Rotate the private key in GitHub settings if it ever leaks, then update
  `.env`. Never put the key in git, logs, or error messages.
- Two workers in production must share one Redis, or each keeps its own
  cache and may mint duplicate tokens (harmless, just extra API calls).
- The pgvector extension migration is a separate task. It is not part of
  this authentication work.
