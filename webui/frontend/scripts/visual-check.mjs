import { chromium } from "@playwright/test";
import fs from "node:fs/promises";
import path from "node:path";

const root = process.cwd();
const outDir = path.join(root, "test-artifacts");
const baseUrl = process.env.TRADINGAGENTS_WEB_URL || "http://127.0.0.1:8799";
const pages = ["run", "recommend", "models", "reports", "diagnostics", "logs"];
const viewports = [
  { name: "desktop", width: 1440, height: 950 },
  { name: "mobile", width: 390, height: 844 },
];

async function launchBrowser() {
  try {
    return await chromium.launch({ channel: "msedge", headless: true });
  } catch {
    try {
      return await chromium.launch({ channel: "chrome", headless: true });
    } catch {
      return await chromium.launch({ headless: true });
    }
  }
}

async function inspectPage(page, label) {
  const result = await page.evaluate(() => {
    const doc = document.documentElement;
    const bodyText = document.body.innerText || "";
    const appShell = document.querySelector(".app-shell");
    const visibleCards = Array.from(document.querySelectorAll(".card")).filter((node) => {
      const rect = node.getBoundingClientRect();
      return rect.width > 20 && rect.height > 20;
    }).length;
    const overflowing = doc.scrollWidth - window.innerWidth;
    const replacementChars = (bodyText.match(/\uFFFD/g) || []).length;
    return {
      title: document.title,
      bodyLength: bodyText.length,
      hasAppShell: Boolean(appShell),
      visibleCards,
      horizontalOverflow: overflowing > 2 ? overflowing : 0,
      replacementChars,
    };
  });

  const failures = [];
  if (!result.hasAppShell) failures.push(`${label}: app shell missing`);
  if (result.bodyLength < 80) failures.push(`${label}: page looks blank`);
  if (result.visibleCards < 1) failures.push(`${label}: no visible panels`);
  if (result.horizontalOverflow) failures.push(`${label}: horizontal overflow ${result.horizontalOverflow}px`);
  if (result.replacementChars) failures.push(`${label}: contains replacement characters`);
  return failures;
}

await fs.mkdir(outDir, { recursive: true });
const browser = await launchBrowser();
const failures = [];
const consoleErrors = [];

for (const viewport of viewports) {
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    deviceScaleFactor: 1,
  });
  const page = await context.newPage();
  page.on("console", (message) => {
    if (message.type() === "error") {
      consoleErrors.push(`${viewport.name}: ${message.text()}`);
    }
  });
  page.on("pageerror", (error) => {
    consoleErrors.push(`${viewport.name}: ${error.message}`);
  });

  for (const id of pages) {
    const label = `${viewport.name}-${id}`;
    await page.goto(`${baseUrl}/#${id}`, { waitUntil: "domcontentloaded" });
    await page.waitForSelector(".app-shell", { timeout: 10000 });
    failures.push(...(await inspectPage(page, label)));
    await page.screenshot({
      path: path.join(outDir, `${label}.png`),
      fullPage: true,
    });
  }

  await page.goto(`${baseUrl}/#recommend`, { waitUntil: "domcontentloaded" });
  await page.selectOption("select[name='llm_mode']", "api");
  await page.waitForSelector("input[name='llm_api_key']", { timeout: 5000 });
  await page.selectOption("select[name='llm_mode']", "ollama");
  await page.waitForSelector("input[name='llm_base_url']", { timeout: 5000 });

  await page.goto(`${baseUrl}/#reports`, { waitUntil: "domcontentloaded" });
  const reportCount = await page.locator(".report-item").count();
  if (reportCount > 0) {
    await page.locator(".report-item .danger-link").first().click();
    await page.waitForSelector(".delete-confirm", { timeout: 5000 });
    await page.getByRole("button", { name: "取消" }).click();
  }

  await context.close();
}

await browser.close();

if (consoleErrors.length) {
  failures.push(...consoleErrors.map((item) => `console error: ${item}`));
}

if (failures.length) {
  console.error(failures.join("\n"));
  process.exit(1);
}

console.log(`visual check passed; screenshots: ${outDir}`);
