/**
 * One visit to SpecDiff in a real browser, from an empty library to decisions about code. Each step
 * continues where the one before it ended. Run it with `scripts/check_screens.py`.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, before, test as step } from "node:test";

import type { AxeResults } from "axe-core";
import { type Browser, chromium, type Locator, type Page } from "playwright-core";

// With SCREENSHOTS, a folder, every inspected screen is saved there as a picture.
const { API_URL = "", SCREENS_URL = "", SPECS = "", SCREENSHOTS } = process.env;
const WIDTHS = [1440, 1024, 375];
const TIMEOUT = 10_000;
const axe = await readFile(createRequire(import.meta.url).resolve("axe-core/axe.min.js"), "utf8");
const spec = (name: string) => join(SPECS, name);
const textFile = (name: string, text: string) => ({ name, mimeType: "text/plain", buffer: Buffer.from(text) });

let browser: Browser;
let page: Page;
const problems: string[] = []; // What the browser complained about.

before(async () => {
  const stored: unknown = await (await fetch(`${API_URL}/api/sources`)).json();
  assert.deepEqual(stored, [], "The steps store documents, so they need an empty library of their own.");
  browser = await launch();
  page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
  await page.route(
    (url) => url.pathname.startsWith("/api/"),
    (route) => {
      const { pathname, search } = new URL(route.request().url());
      return route.continue({ url: API_URL + pathname + search });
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
});

after(() => browser?.close());

/** Every step needs the ones before it, so after a failure the others are skipped. */
let failed = false;
function test(name: string, run: () => Promise<void>): void {
  void step(name, async (context) => {
    if (failed) return context.skip("an earlier step failed");
    try {
      await run();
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
      return await chromium.launch({ channel });
    } catch (error) {
      failures.push(error);
    }
  }
  throw new AggregateError(failures, "Install Chrome or Edge to test the screens.");
}

const button = (name: string | RegExp, within: Page | Locator = page) => within.getByRole("button", { name });
const heading = (name: string) => page.getByRole("heading", { name, exact: true });
const row = (text: string) => page.locator("li.row").filter({ hasText: text });
const shown = (locator: Locator) => locator.waitFor({ state: "visible" });
const gone = (locator: Locator) => locator.waitFor({ state: "hidden" });
const hasFocus = (locator: Locator) => locator.evaluate((element) => element === document.activeElement);

async function eventually(check: () => Promise<boolean>, message: string): Promise<void> {
  const end = Date.now() + TIMEOUT;
  while (!(await check())) {
    assert.ok(Date.now() < end, message);
    await page.waitForTimeout(50);
  }
}

/** Check what is on the screen now: accessibility in both color schemes, and every width. */
async function inspect(name: string): Promise<void> {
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

const choose = (files: Parameters<Locator["setInputFiles"]>[0]) =>
  page.locator('input[type="file"]').setInputFiles(files);

test("a first document is stored", async () => {
  await page.goto(SCREENS_URL);
  await shown(page.getByText("Nothing is stored yet."));
  await inspect("empty library");
  await choose(spec("security-v1.md"));
  const name = page.getByLabel("Name of the new document");
  await shown(name);
  await name.fill("Security rules");
  await inspect("chosen file");
  await button("Save document").click();
  await shown(page.getByText("Saved as Security rules."));
  await shown(page.getByRole("link", { name: "Security rules", exact: true }));
});

test("a file without text is refused and says why", async () => {
  await choose(textFile("blank.txt", " \n\n"));
  await shown(page.getByText("There is no text in this file."));
  await inspect("refused file");
  await button("Done").click();
  await gone(page.getByText("There is no text in this file."));
});

test("a new version finds its document and shows what changed", async () => {
  await choose(spec("security-v2.md"));
  await shown(page.getByText("This looks like a new version of “Security rules”."));
  await button("Save and show changes").click();
  await page.waitForURL(/\/compare\?/);
  await shown(row("15 minutes of inactivity").getByText("Changed meaning"));
  await inspect("comparison");
  await button(/^Minor edits/).click();
  await gone(row("15 minutes of inactivity"));
  const version = row("Version 2");
  await shown(version.getByText("Version number"));
  assert.equal(await button(/affected code/, version).count(), 0);
  await button(/^Show evidence/, version).click();
  await shown(version.getByText("security-v2.md").first());
  await inspect("minor edits with evidence");
  await button(/^All/).click();
});

test("affected code is found, checked and decided about", async () => {
  const change = row("15 minutes of inactivity");
  await button(/^Find affected code/, change).click();
  const place = change.locator("ol > li").filter({ hasText: "app/auth/session.py" }).first();
  await shown(place);

  await button(/^Ask AI/, place).click();
  const answer = place.getByRole("group", { name: /^AI answer/ });
  await shown(answer);
  await eventually(() => hasFocus(answer), "the keyboard continues from the answer");

  const needsWork = button(/^Needs work/, place);
  await needsWork.click();
  await shown(change.getByText("You decided about 1 of"));
  assert.equal(await needsWork.getAttribute("aria-pressed"), "true");
  await inspect("affected code");
  await button(/^Undo/, place).click();
  await gone(change.getByText("You decided about 1 of"));

  await button(/^Related/, place).click();
  await shown(change.getByRole("heading", { name: "Linked files" }));
  await needsWork.click();
  await shown(change.getByText("You decided about 1 of"));
});

test("decisions are still there after a reload", async () => {
  await page.reload();
  const change = row("15 minutes of inactivity");
  await button(/^Find affected code/, change).click();
  await shown(change.getByRole("heading", { name: "Linked files" }));
  await shown(change.getByText("You decided about 1 of"));
});

test("a document can go back to an earlier version", async () => {
  await page.getByRole("link", { name: "History" }).click();
  await shown(heading("Security rules"));
  await choose(spec("security-v2.md"));
  await shown(page.getByText("so there is nothing to save."));
  assert.equal(await button(/^Save/).count(), 0);
  await button("Done").click();

  await choose(spec("security-v1.md"));
  await shown(page.getByText("This exact file is an earlier version of “Security rules”."));
  await inspect("earlier version");
  await button("Save and show changes").click();
  await page.waitForURL(/\/compare\?/);
  await shown(row("60 minutes of inactivity").getByText("Changed meaning"));
  await page.getByRole("link", { name: "History" }).click();
  await shown(page.getByRole("rowheader", { name: /^Version 3, current/ }));
  await inspect("history");
});

test("a document can be renamed with the keyboard", async () => {
  const rename = button("Rename");
  await rename.focus();
  await page.keyboard.press("Enter");
  const name = page.getByLabel("New name");
  await eventually(() => hasFocus(name), "the keyboard is in the name");
  await page.keyboard.press("Escape");
  await eventually(() => hasFocus(rename), "the keyboard is back at the button");

  await page.keyboard.press("Enter");
  await name.fill("Access rules");
  await inspect("renaming");
  await page.keyboard.press("Enter");
  await shown(heading("Access rules"));
  await gone(name);
  await page.getByRole("link", { name: "Documents" }).first().click();
  await shown(page.getByRole("link", { name: "Access rules", exact: true }));
  await inspect("library");
});

test("two files with the same text become one document", async () => {
  const text = "# Travel\n\nStaff shall book trips two weeks ahead.\n";
  await choose([textFile("travel.txt", text), textFile("travel copy.txt", text)]);
  await button("Save 2 files").click();
  await shown(page.getByText("Saved as Travel."));
  await shown(page.getByText("so there is nothing to save."));
  await shown(page.getByRole("link", { name: "Travel", exact: true }));
  assert.equal(await page.locator("table.documents tbody tr").count(), 2);
  await button("Done").click();
});

test("a name that is in use is refused", async () => {
  await page.getByRole("link", { name: "Travel", exact: true }).click();
  await button("Rename").click();
  await page.getByLabel("New name").fill("Access rules");
  await button("Save name").click();
  await shown(page.getByText("A document with this name already exists."));
  await inspect("refused name");
  await button("Cancel").click();
  await shown(heading("Travel"));
});

test("the metrics are shown", async () => {
  await page.getByRole("link", { name: "Metrics" }).click();
  await shown(heading("Metrics"));
  await page.waitForLoadState("networkidle");
  await inspect("metrics");
});

test("wrong addresses say so", async () => {
  for (const [path, title] of [
    ["/nothing-here", "Page not found"],
    ["/documents/not-complete", "No such document"],
    ["/compare?source=00000000-0000-4000-8000-000000000000", "No such document"],
    ["/compare", "No document chosen"],
  ] as const) {
    await page.goto(SCREENS_URL + path);
    await shown(heading(title));
    await inspect(path);
  }
});
