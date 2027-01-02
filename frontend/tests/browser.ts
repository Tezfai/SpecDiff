/** What the steps in a real browser share: one browser, one page, and short names for what is on it. */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test as step } from "node:test";

import type { AxeResults } from "axe-core";
import { type Browser, chromium, type Locator, type Page } from "playwright-core";

import { Recording } from "./recording.ts";

// With SCREENSHOTS, a folder, screens are saved there as pictures. With WATCH, a person can follow.
// With RECORD, a file, the steps are as slow and become a video.
const { SPECS = "", SCREENSHOTS, WATCH, RECORD } = process.env;
const WIDTHS = [2560, 1440, 1024, 375];
const SLOW = Boolean(WATCH || RECORD);
const TIMEOUT = SLOW ? 60_000 : 10_000;
const PAUSE = 1500; // After each step of a video, in milliseconds.
const recording = RECORD ? new Recording() : undefined;
const axe = await readFile(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
export const spec = (name: string) => join(SPECS, name);
export const textFile = (name: string, text: string) => ({ name, mimeType: "text/plain", buffer: Buffer.from(text) });

let browser: Browser | undefined;
export let page: Page;
export const problems: string[] = []; // What the browser complained about.

/** A new window without cookies, whose calls all go to this API. */
export async function openPage(api: string): Promise<void> {
  browser ??= await launch();
  page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
  await page.route(
    (url) => url.pathname.startsWith("/api/"),
    (route) => {
      const { pathname, search } = new URL(route.request().url());
      return route.continue({ url: api + pathname + search });
    },
  );
  page.setDefaultTimeout(TIMEOUT);
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => {
    // The browser also reports each refused request. Steps that expect one check what is shown.
    if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) {
      problems.push(message.text());
    }
  });
  await recording?.start(page);
}

after(async () => {
  try {
    if (browser && RECORD && !failed) await recording?.save(browser, RECORD);
  } finally {
    await browser?.close();
  }
});

/** Every step needs the ones before it, so after a failure the others are skipped. */
let failed = false;
export function test(name: string, run: () => Promise<void>): void {
  void step(name, async (context) => {
    if (failed) return context.skip("an earlier step failed");
    try {
      recording?.scene(name);
      await run();
      if (recording) await page.waitForTimeout(PAUSE);
    } catch (error) {
      failed = true;
      const text = await page.locator("main").innerText({ timeout: 1000 }).catch(() => "nothing");
      context.diagnostic(`At ${page.url()} the screen showed:\n${text.slice(0, 1500)}`);
      throw error;
    }
  });
}

/** Use a browser that is installed already. Nothing is downloaded. */
async function launch(): Promise<Browser> {
  const failures: unknown[] = [];
  for (const channel of ["chrome", "msedge"]) {
    try {
      return await chromium.launch({ channel, headless: !WATCH, slowMo: SLOW ? 900 : 0 });
    } catch (error) {
      failures.push(error);
    }
  }
  throw new AggregateError(failures, "Install Chrome or Edge to test the screens.");
}

export const button = (name: string | RegExp, within: Page | Locator = page) => within.getByRole("button", { name });
export const heading = (name: string) => page.getByRole("heading", { name, exact: true });
export const row = (text: string) => page.locator("li.row").filter({ hasText: text });
export const shown = (locator: Locator) => locator.waitFor({ state: "visible" });
export const gone = (locator: Locator) => locator.waitFor({ state: "hidden" });
export const hasFocus = (locator: Locator) => locator.evaluate((element) => element === document.activeElement);

export async function eventually(check: () => Promise<boolean>, message: string): Promise<void> {
  const end = Date.now() + TIMEOUT;
  while (!(await check())) {
    assert.ok(Date.now() < end, message);
    await page.waitForTimeout(50);
  }
}

/** Check what is on the screen now: accessibility in both color schemes, and every width. */
export async function inspect(name: string): Promise<void> {
  // The title comes a moment after a new page. If it never comes, this fails.
  await page.waitForFunction(() => document.title !== "");
  await page.evaluate(axe);
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    const found = await page.evaluate(
      () => (window as unknown as { axe: { run: () => Promise<AxeResults> } }).axe.run(),
    );
    const violations = found.violations.map(
      (item) => `${item.id}: ${item.nodes.map((node) => node.html.slice(0, 200)).join(" | ")}`,
    );
    assert.deepEqual(violations, [], `${name}, ${colorScheme}`);
  }
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    assert.ok(wide <= 0, `${name} is ${wide} pixels too wide at ${width}`);
    if (SCREENSHOTS) {
      const file = `${name.replace(/\W+/g, "-")}-${width}.png`;
      await page.screenshot({ path: join(SCREENSHOTS, file), fullPage: true });
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  assert.deepEqual(problems, [], `${name}: messages of the browser`);
}

export const choose = (files: Parameters<Locator["setInputFiles"]>[0]) =>
  page.locator('input[type="file"]').setInputFiles(files);

/** Save a picture of what a person sees now, if someone wants pictures. */
export async function picture(name: string): Promise<void> {
  if (SCREENSHOTS) await page.screenshot({ path: join(SCREENSHOTS, `${name}.png`) });
}
