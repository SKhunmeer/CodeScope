// Capture frontend redesign preview screenshots with puppeteer-core + system Chrome.
// Usage: DEMO_PASSWORD=... node scripts/screenshots.mjs
// Requires: backend on :8000, frontend dev server on :3000, demo seed applied.
// Screenshots go to ../screenshots/ (gitignored). Demo data is labeled in-app.
import puppeteer from "puppeteer-core";
import { mkdir } from "node:fs/promises";

const BASE = process.env.FRONTEND_URL ?? "http://localhost:3000";
const EMAIL = process.env.DEMO_EMAIL ?? "demo@codescope.local";
const PASSWORD = process.env.DEMO_PASSWORD ?? "demo-password-change-me";
const CHROME =
  process.env.CHROME_PATH ??
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const OUT = new URL("../screenshots/", import.meta.url).pathname;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitForText(page, text, timeout = 20000) {
  await page.waitForFunction(
    (t) => document.body && document.body.innerText.includes(t),
    { timeout },
    text,
  );
}

async function clickByText(page, text) {
  await page.evaluate((t) => {
    const el = [...document.querySelectorAll("a, button")].find((b) =>
      b.textContent.includes(t),
    );
    el?.click();
  }, text);
}

async function main() {
  await mkdir(OUT, { recursive: true });
  const browser = await puppeteer.launch({
    executablePath: CHROME,
    headless: "new",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(`console: ${m.text()}`);
  });
  await page.setViewport({ width: 1440, height: 900 });

  // 1) Public landing (first experience, no sign-in wall).
  await page.goto(`${BASE}/`, { waitUntil: "networkidle2", timeout: 30000 });
  await waitForText(page, "Review pull requests with evidence");
  await page.screenshot({ path: `${OUT}01-landing.png`, fullPage: true });

  // 2) Login reachable from landing CTA (honors ?next=/app).
  await clickByText(page, "Open the workspace");
  await waitForText(page, "Sign in to your workspace");
  await page.screenshot({ path: `${OUT}02-login.png`, fullPage: true });

  // 3) Real login -> workspace Overview.
  await page.type("#email", EMAIL);
  await page.type("#password", PASSWORD);
  await clickByText(page, "Sign in");
  await waitForText(page, "Recent pull requests");
  await sleep(1500);
  await page.screenshot({ path: `${OUT}03-overview.png`, fullPage: true });

  // 4) Repositories.
  await page.goto(`${BASE}/app/repositories`, { waitUntil: "networkidle2" });
  await waitForText(page, "connected through your GitHub App");
  await sleep(800);
  await page.screenshot({ path: `${OUT}04-repositories.png`, fullPage: true });

  // 5) Repo PR list (click widgets repo).
  await clickByText(page, "acme-demo-org/widgets");
  await waitForText(page, "Add user search endpoint");
  await sleep(800);
  await page.screenshot({ path: `${OUT}05-repo-pull-requests.png`, fullPage: true });

  // 6) Pull Requests workspace page.
  await page.goto(`${BASE}/app/pull-requests`, { waitUntil: "networkidle2" });
  await waitForText(page, "grouped by state");
  await sleep(800);
  await page.screenshot({ path: `${OUT}06-pull-requests.png`, fullPage: true });

  // 7) AI review details (click the search PR's review link, not the first row).
  await page.evaluate(() => {
    const links = [...document.querySelectorAll("a")];
    const title = links.find((a) => a.textContent.includes("Add user search endpoint"));
    const row = title?.closest("li");
    const review = row
      ? [...row.querySelectorAll("a")].find((a) => a.textContent.includes("Latest AI review"))
      : undefined;
    (review ?? title)?.click();
  });
  await waitForText(page, "SQL injection via f-string query");
  await sleep(800);
  await page.screenshot({ path: `${OUT}07-ai-review-detail.png`, fullPage: true });

  // 8) Review History (publications; /app/activity redirects here).
  await page.goto(`${BASE}/app/history`, { waitUntil: "networkidle2" });
  await waitForText(page, "publication attempt");
  await sleep(800);
  await page.screenshot({ path: `${OUT}08-activity.png`, fullPage: true });

  // 9) Settings.
  await page.goto(`${BASE}/app/settings`, { waitUntil: "networkidle2" });
  await waitForText(page, "GitHub App installations");
  await sleep(800);
  await page.screenshot({ path: `${OUT}09-settings.png`, fullPage: true });

  // 9b) Analytics.
  await page.goto(`${BASE}/app/analytics`, { waitUntil: "networkidle2" });
  await waitForText(page, "Real counts from the backend");
  await sleep(800);
  await page.screenshot({ path: `${OUT}09b-analytics.png`, fullPage: true });

  // 10) Light theme overview (toggle from dark default).
  await page.goto(`${BASE}/app`, { waitUntil: "networkidle2" });
  await waitForText(page, "Recent pull requests");
  await clickByText(page, "Theme");
  await sleep(700);
  await page.screenshot({ path: `${OUT}10-overview-light.png`, fullPage: true });
  await clickByText(page, "Theme"); // back to dark for mobile shot consistency

  // 11) Mobile landing.
  await page.setViewport({ width: 390, height: 844 });
  await page.goto(`${BASE}/`, { waitUntil: "networkidle2" });
  await waitForText(page, "Review pull requests with evidence");
  await sleep(600);
  await page.screenshot({ path: `${OUT}11-landing-mobile.png`, fullPage: true });

  // 12) Mobile overview.
  await page.goto(`${BASE}/app`, { waitUntil: "networkidle2" });
  await waitForText(page, "Recent pull requests");
  await sleep(600);
  await page.screenshot({ path: `${OUT}12-overview-mobile.png`, fullPage: true });

  // 13) Collapsed sidebar (icons only) on desktop.
  await page.setViewport({ width: 1440, height: 900 });
  await page.goto(`${BASE}/app`, { waitUntil: "networkidle2" });
  await waitForText(page, "Recent pull requests");
  await page.click('button[aria-label="Collapse sidebar"]');
  await sleep(600);
  await page.screenshot({ path: `${OUT}13-overview-collapsed.png`, fullPage: true });
  await page.click('button[aria-label="Expand sidebar"]');

  console.log("console/page errors:", errors.length ? errors : "(none)");
  await browser.close();
  console.log(`Screenshots written to ${OUT}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
