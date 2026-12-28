/**
 * One visit to SpecDiff in a real browser, from an empty library to decisions about code. Each step
 * continues where the one before it ended. Run it with `scripts/check_screens.py`.
 */

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, before, test as step } from "node:test";

import type { AxeResults } from "axe-core";
import { type Browser, chromium, type Locator, type Page } from "playwright-core";

// With SCREENSHOTS, a folder, every inspected screen is saved there as a picture.
const { API_URL = "", SCREENS_URL = "", SPECS = "", SHOP = "", SIGN_IN_API_URL = "", SCREENSHOTS } = process.env;
const WIDTHS = [2560, 1440, 1024, 375];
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
  await openPage(API_URL);
});

/** A new window without cookies, whose calls all go to this API. */
async function openPage(api: string): Promise<void> {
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
}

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

test("a script that got into a page does not run", async () => {
  const tried = await page.evaluate(async () => {
    const blocked: string[] = [];
    document.addEventListener("securitypolicyviolation", (event) => blocked.push(event.effectiveDirective));
    const holder = document.createElement("div");
    holder.innerHTML = `<img src="missing.png" onerror="document.title = 'taken over'">`;
    document.body.append(holder);
    const sent = await fetch("https://example.invalid/").then(
      () => true,
      () => false,
    );
    await new Promise((resolve) => setTimeout(resolve, 500));
    holder.remove();
    return { blocked, sent, title: document.title };
  });
  assert.notEqual(tried.title, "taken over");
  assert.equal(tried.sent, false);
  assert.deepEqual(tried.blocked.sort(), ["connect-src", "script-src-attr"]);
  // The browser reports both attempts. Anything else is a real problem.
  const reports = problems.splice(0);
  assert.ok(reports.every((report) => report.includes("Content Security Policy")), reports.join("\n"));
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
  await shown(change.getByText("Decided: 1 of"));
  assert.equal(await needsWork.getAttribute("aria-pressed"), "true");
  await inspect("affected code");
  await button("Write an issue", change).click();
  const issue = change.getByRole("region", { name: "Issue for this change" });
  await eventually(() => hasFocus(issue.getByLabel("Title")), "the keyboard is in the title");
  await shown(issue.getByText("This repository is not on GitHub for SpecDiff"));
  assert.equal(await button(/^Approve/, issue).count(), 0);
  await inspect("text to copy");
  await button("Close", issue).click();
  await button(/^Undo/, place).click();
  await gone(change.getByText("Decided: 1 of"));

  await button(/^Related/, place).click();
  await shown(change.getByRole("heading", { name: "Linked files" }));
  const kinds = change.getByRole("group", { name: /^What app\/auth\/session\.py does/ });
  await shown(kinds.getByText("Its name suggests “Builds it”."));
  await button(/^Builds it/, kinds).click();
  await gone(kinds.getByText("Its name suggests"));
  assert.equal(await button(/^Builds it/, kinds).getAttribute("aria-pressed"), "true");
  await needsWork.click();
  await shown(change.getByText("Decided: 1 of"));
});

test("questions that wait are shown and can be taken back", async () => {
  const change = row("15 minutes of inactivity");
  const total = await change.locator("ol > li").count();
  assert.ok(total > 2);
  await shown(change.getByText(`AI has answered 1 of ${total}`));
  // The made-up model answers at once, so here the server seems to have no worker.
  const note = "Nothing is being asked right now.";
  const places = /\/checks(\/start)?$/;
  await page.route(places, async (route) => {
    const { pathname } = new URL(route.request().url());
    const answer = await route.fetch({ url: API_URL + pathname.replace("/start", "") });
    const known = (await answer.json()) as { findings: Record<string, unknown> };
    const { pieces } = route.request().postDataJSON() as { pieces: string[] };
    const waiting = pieces.filter((piece) => !(piece in known.findings));
    await route.fulfill({ response: answer, json: { ...known, waiting, note } });
  });
  await button(`Ask AI about the other ${total - 1}`, change).click();
  await shown(change.getByText(`${total - 1} still to come.`));
  await shown(change.getByText(note));
  assert.equal(await change.getByText("Waiting for AI…").count(), total - 1);
  await eventually(() => hasFocus(change.getByText(/still to come/)), "the keyboard continues from the status");
  await inspect("waiting for answers");
  await button("Stop asking", change).click();
  await shown(button(`Ask AI about the other ${total - 1}`, change));
  await page.unroute(places);
});

test("the AI is asked about all other places in the background", async () => {
  const change = row("15 minutes of inactivity");
  const total = await change.locator("ol > li").count();
  await button(`Ask AI about the other ${total - 1}`, change).click();
  await shown(change.getByText(`AI has answered ${total} of ${total}`));
  assert.equal(await change.getByRole("group", { name: /^AI answer/ }).count(), total);
  assert.equal(await button(/^Ask AI/, change).count(), 0);
  await inspect("all places answered");
});

test("decisions are still there after a reload", async () => {
  await page.reload();
  const change = row("15 minutes of inactivity");
  await button(/^Find affected code/, change).click();
  await shown(change.getByRole("heading", { name: "Linked files" }));
  await shown(change.getByText("builds this requirement."));
  await shown(change.getByText("Decided: 1 of"));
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

test("a repository on GitHub is followed", async () => {
  await page.getByRole("link", { name: "Repositories" }).click();
  await shown(heading("Repositories"));
  await shown(page.getByRole("rowheader", { name: "ledgerlite On this computer" }));
  const name = page.getByLabel("Public repository on GitHub");
  for (const [wrong, answer] of [
    ["shop", "Write the repository as owner/name"],
    ["acme/nothing", "GitHub has no public repository with this name."],
  ] as const) {
    await name.fill(wrong);
    await page.keyboard.press("Enter");
    await shown(page.getByRole("alert").filter({ hasText: answer }));
    await eventually(() => hasFocus(name), "the keyboard stays in the name");
  }
  await inspect("refused repository");

  await name.fill("acme/shop");
  await page.keyboard.press("Enter");
  const shop = page.getByRole("row").filter({ hasText: "acme/shop" });
  await shown(shop.getByText("Last checked"));
  await gone(page.getByRole("alert").filter({ hasText: "GitHub" }));
  await shown(shop.getByText("1 file"));
  const commit = shop.locator("code");
  const first = await commit.innerText();

  await writeFile(join(SHOP, "timeout.md"), "Sessions end after 60 minutes.\n");
  const identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"];
  execFileSync("git", ["add", "."], { cwd: SHOP });
  execFileSync("git", [...identity, "commit", "-q", "-m", "Second"], { cwd: SHOP });
  const look = button("Check now for new commits in acme/shop");
  await look.focus();
  await page.keyboard.press("Enter");
  await shown(shop.getByText("2 files"));
  await shown(shop.getByText("Last checked"));
  assert.notEqual(await commit.innerText(), first);
  assert.ok(await hasFocus(look), "the keyboard stays at the button");
  await inspect("repositories");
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

const signIn = async (name: string) => {
  await page.getByRole("link", { name: "Sign in with GitHub" }).click();
  await page.getByRole("link", { name: `Continue as ${name}` }).click();
};

test("only invited people can sign in", async () => {
  await page.close();
  await openPage(SIGN_IN_API_URL);
  await page.goto(`${SCREENS_URL}/metrics`);
  await shown(heading("Sign in"));
  assert.equal(await page.getByRole("navigation").count(), 0);
  await inspect("sign in");
  await signIn("Bob");
  await shown(page.getByRole("alert").filter({ hasText: "You are not invited" }));
  await inspect("not invited");

  await page.goto(`${SCREENS_URL}/metrics`);
  await signIn("Ada");
  await shown(heading("Metrics")); // The page that was asked for.
  await page.getByRole("link", { name: "People" }).click();
  await page.getByLabel("GitHub name").fill("nobody");
  await button("Add person").click();
  await shown(page.getByText("GitHub has no person with this name."));
  await page.getByLabel("GitHub name").fill("bob");
  await page.getByLabel("Role of the new person").selectOption("viewer");
  await button("Add person").click();
  await shown(page.getByRole("rowheader", { name: "Bob" }));
  await button("Remove Ada").click();
  await shown(page.getByRole("alert").filter({ hasText: "Someone must stay admin." }));
  await inspect("people");
  await page.getByRole("link", { name: "Repositories" }).click();
  await page.getByLabel("Repository on GitHub", { exact: true }).fill("acme/vault");
  await button("Add repository").click();
  const vault = page.getByRole("row", { name: /acme\/vault/ });
  await shown(vault.getByText("Private, on GitHub"));
  await shown(vault.getByText("Last checked"));
  await inspect("private repository");
});

test("an issue is created only after someone approved its text", async () => {
  await page.getByRole("link", { name: "Documents" }).first().click();
  await page.getByRole("link", { name: "Access rules", exact: true }).click();
  await page.getByRole("link", { name: /^See changes in version 2/ }).click();
  await page.waitForURL(/\/compare\?/);
  await page.getByLabel("Code to search").selectOption({ label: "acme/vault" });
  const change = row("15 minutes of inactivity");
  await button(/^Find affected code/, change).click();
  const place = change.locator("ol > li").filter({ hasText: "session.py" }).first();
  await button(/^Needs work/, place).click();
  await button("Write an issue", change).click();
  const issue = change.getByRole("region", { name: "Issue for this change" });
  await shown(issue.getByText("Everyone who can open acme/vault can read this issue."));
  const text = issue.getByLabel("Text");
  assert.match(await text.inputValue(), /- \[ \] `session\.py`, \[lines 1 to 2\]\(/);
  await inspect("issue to approve");

  await text.fill("password = h4rd2gue55");
  await button("Approve and create on GitHub", issue).click();
  await shown(issue.getByRole("alert").filter({ hasText: "seems to hold a password" }));
  await text.fill("Sessions end earlier now.");
  await issue.getByLabel("Title").fill("End sessions earlier");
  await button("Approve and create on GitHub", issue).click();
  await shown(issue.getByRole("link", { name: "Issue 1: End sessions earlier" }));
  await shown(issue.getByText("Approved by Ada"));
  assert.equal(await button("Write an issue", issue).count(), 0);
  assert.ok(await hasFocus(issue.getByRole("heading")), "the keyboard continues from the heading");
  await inspect("created issue");
  await button("Sign out").click();
  await shown(heading("Sign in"));
});

test("a viewer sees everything and no buttons to change it", async () => {
  await signIn("Bob");
  await shown(page.getByRole("link", { name: "Access rules", exact: true }));
  assert.equal(await page.locator('input[type="file"]').count(), 0);
  assert.equal(await page.getByRole("link", { name: "People" }).count(), 0);
  await inspect("library for a viewer");
  await page.getByRole("link", { name: "Access rules", exact: true }).click();
  await shown(heading("Access rules"));
  assert.equal(await button("Rename").count(), 0);
  assert.equal(await page.locator('input[type="file"]').count(), 0);
  await inspect("document for a viewer");
  // The session ends while the page is open.
  await page.context().clearCookies();
  await page.getByRole("link", { name: "Metrics" }).click();
  await shown(heading("Sign in"));
});
