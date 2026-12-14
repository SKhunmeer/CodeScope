// Capture Task 7 preview screenshots with puppeteer-core + system Chrome.
// Usage: DEMO_PASSWORD=... node scripts/screenshots.mjs
// Requires: backend on :8000, frontend on :3000, demo seed applied.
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

async function waitForText(page, text, timeout = 15000) {
  await page.waitForFunction(
    (t) => document.body && document.body.innerText.includes(t),
    { timeout },
    text,
  );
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

  // 1) Login page (unauthenticated).
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle2", timeout: 30000 });
  await waitForText(page, "Sign in to the AI code review dashboard");
  await page.screenshot({ path: `${OUT}01-login.png`, fullPage: true });

  // 2) Real login through the UI.
  await page.type("#email", EMAIL);
  await page.type("#password", PASSWORD);
  await page.evaluate(() => {
    const btn = [...document.querySelectorAll("button")].find((b) => b.textContent.includes("Sign in"));
    btn?.click();
  });
  await waitForText(page, "Recent pull requests");
  await sleep(1200);
  await page.screenshot({ path: `${OUT}02-dashboard.png`, fullPage: true });

  // 3) GitHub connection.
  await page.goto(`${BASE}/github`, { waitUntil: "networkidle2" });
  await waitForText(page, "GitHub App installations");
  await sleep(800);
  await page.screenshot({ path: `${OUT}03-github.png`, fullPage: true });

  // 4) Repositories.
  await page.goto(`${BASE}/repositories`, { waitUntil: "networkidle2" });
  await waitForText(page, "connected through your GitHub App");
  await sleep(800);
  await page.screenshot({ path: `${OUT}04-repositories.png`, fullPage: true });

  // 5) Repository PR listing (widgets repo).
  await page.evaluate(() => {
    const link = [...document.querySelectorAll("a")].find((a) => a.textContent.includes("acme-demo-org/widgets"));
    link?.click();
  });
  await waitForText(page, "Add user search endpoint");
  await sleep(800);
  await page.screenshot({ path: `${OUT}05-repo-pull-requests.png`, fullPage: true });

  // 6) AI review details.
  await page.evaluate(() => {
    const link = [...document.querySelectorAll("a")].find((a) => a.textContent.includes("Open latest AI review"));
    link?.click();
  });
  await waitForText(page, "SQL injection via f-string query");
  await sleep(800);
  await page.screenshot({ path: `${OUT}06-ai-review-detail.png`, fullPage: true });

  // 7) Publications.
  await page.goto(`${BASE}/publications`, { waitUntil: "networkidle2" });
  await waitForText(page, "publication attempt");
  await sleep(800);
  await page.screenshot({ path: `${OUT}07-publications.png`, fullPage: true });

  // 8) Dark theme (dashboard) — via the theme toggle button.
  await page.goto(`${BASE}/`, { waitUntil: "networkidle2" });
  await waitForText(page, "Recent pull requests");
  await page.evaluate(() => {
    const btn = [...document.querySelectorAll("button")].find((b) =>
      b.textContent.includes("Theme:"),
    );
    btn?.click();
  });
  await sleep(600);
  await page.screenshot({ path: `${OUT}08-dashboard-dark.png`, fullPage: true });

  // 9) Mobile viewport (light theme is the fresh-context default).
  await page.setViewport({ width: 390, height: 844 });
  await page.goto(`${BASE}/`, { waitUntil: "networkidle2" });
  await waitForText(page, "Recent pull requests");
  await sleep(600);
  await page.screenshot({ path: `${OUT}09-dashboard-mobile.png`, fullPage: true });

  console.log("console/page errors:", errors.length ? errors : "(none)");
  await browser.close();
  console.log(`Screenshots written to ${OUT}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
