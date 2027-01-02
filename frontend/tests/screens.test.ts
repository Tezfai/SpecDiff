/**
 * One visit to SpecDiff in a real browser, from an empty library to decisions about code. Each step
 * continues where the one before it ended. Run it with `scripts/check_screens.py`.
 */

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { before } from "node:test";

import {
  button,
  choose,
  eventually,
  gone,
  hasFocus,
  heading,
  inspect,
  openPage,
  page,
  problems,
  row,
  shown,
  spec,
  test,
  textFile,
} from "./browser.ts";

const { API_URL = "", SCREENS_URL = "", SHOP = "", SIGN_IN_API_URL = "" } = process.env;

before(async () => {
  const stored: unknown = await (await fetch(`${API_URL}/api/sources`)).json();
  assert.deepEqual(stored, [], "The steps store documents, so they need an empty library of their own.");
  await openPage(API_URL);
});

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

test("documents are sorted into folders", async () => {
  const link = (name: string) => page.getByRole("link", { name, exact: true });
  assert.equal(await page.getByRole("group", { name: "Folders" }).count(), 0);
  await link("Access rules").click();
  await button("Put into a folder").click();
  const field = page.getByLabel(/^Folder/);
  await eventually(() => hasFocus(field), "the keyboard is in the folder");
  await field.fill("Security");
  await page.keyboard.press("Enter");
  await shown(page.getByText("Folder: Security"));
  await eventually(() => hasFocus(button("Change folder")), "the keyboard is back at the button");
  await page.getByRole("link", { name: "Documents" }).first().click();
  await button(/^Security 1$/).click();
  await shown(link("Access rules"));
  await inspect("folders");
  await button(/^All/).click();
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

test("an agreement in Word shows its changes, not its new clause numbers", async () => {
  const agreement = (version: string) => join(spec("../../company"), `supplier-quality-agreement-v${version}.docx`);
  await page.goto(SCREENS_URL);
  await choose(agreement("1.4"));
  await button("Save document").click();
  await shown(page.getByText(/^Saved as Supplier/));
  await choose(agreement("2.0"));
  await shown(page.getByText(/^This looks like a new version of/));
  await button("Save and show changes").click();
  await page.waitForURL(/\/compare\?/);
  await shown(row("within 10 working days").getByText("Changed meaning").first());
  await button(/^All/).click();
  // A new section came before this clause, so 3.2 became 4.2. Nothing else changed.
  const same = row("certificate of conformity");
  await shown(same.getByText("New label"));
  await shown(same.getByRole("heading", { name: "3.2" }));
  await shown(same.getByRole("heading", { name: "4.2" }));
  assert.equal(await same.getByText("Changed meaning").count(), 0);

  // Rules prove an added condition, a new part of a list and another time of day.
  await shown(row("Partial deliveries are accepted").getByText("Condition added"));
  await shown(row("to meet its specification").getByText("Part of a list added"));
  await shown(row("stated in the purchase order between").getByText("Amount changed"));

  // An ordinary sentence without "shall". The answer is stored, so it is there after loading again.
  const sentence = row("supplier named in Schedule 1");
  await button(/^Ask AI about/, sentence).click();
  await shown(sentence.getByText("AI cannot tell either"));
  await page.reload();
  await shown(sentence.getByText("AI cannot tell either"));
  assert.equal(await button(/^Ask AI about/, sentence).count(), 0);
  await inspect("agreement in Word");
});

test("the AI is asked about every unclear change with one button", async () => {
  const rules = (who: string, where: string, what: string, how: string) =>
    `# House rules\n\n${who} shall wait ${where}.\n\nThe porter shall keep ${what}.\n\nParcels shall be stored ${how}.\n`;
  await page.goto(SCREENS_URL);
  await choose(textFile("house-v1.md", rules("Visitors", "near the door", "a diary", "with care")));
  await page.getByLabel("Name of the new document").fill("House rules");
  await button("Save document").click();
  await shown(page.getByText("Saved as House rules."));
  await choose(textFile("house-v2.md", rules("Callers", "near the gate", "a journal", "with caution")));
  await page.getByRole("radio", { name: /^A new version of House rules/ }).check();
  await button("Save and show changes").click();
  await page.waitForURL(/\/compare\?/);
  const askAll = button("Ask AI about all 3");
  await shown(askAll);
  await inspect("questions for the AI");

  // At a limit it stops and says so. Nobody is asked to press again.
  const judgements = "**/judgements";
  await page.route(judgements, (route) =>
    route.fulfill({ status: 429, json: { detail: "The monthly limit is reached." } }),
  );
  await askAll.click();
  await shown(page.getByText("The monthly limit is reached.").first());
  await shown(page.getByText(/A limit is reached, so a person must check the rest/));
  await gone(askAll);
  await page.unroute(judgements);
  await page.reload();

  await askAll.click();
  // Each answer is stored, so nothing is left to ask after loading again.
  const summary = page.getByText("AI has answered 3 of 3 changes");
  await shown(summary);
  await eventually(() => hasFocus(summary), "the keyboard continues from the result");
  await page.reload();
  await shown(summary);
  assert.equal(await button(/^Ask AI/).count(), 0);
});

test("a PDF file replaces the Word file and shows its pages", async () => {
  await page.goto(SCREENS_URL);
  await choose(join(spec("../../company"), "information-security-policy-v3.2.docx"));
  // A few of its passages are like those of the agreement, so SpecDiff asks instead of guessing.
  await page.getByRole("radio", { name: "A new document" }).check();
  await button("Save document").click();
  await shown(page.getByText(/^Saved as Information/));
  await choose(join(spec("../../../evals/company/pdf"), "book", "information-security-policy-v4.0.pdf"));
  await shown(page.getByText(/^This looks like a new version of/));
  await button("Save and show changes").click();
  await page.waitForURL(/\/compare\?/);
  const changed = row("at least 14 characters");
  await shown(changed.getByText("Changed meaning").first());
  await shown(page.getByText(/^A PDF file only says where each letter stands/));
  await button(/^Show evidence/, changed).click();
  await shown(changed.getByText(/v4\.0\.pdf, page 2$/));
  await inspect("policy as PDF");
});

test("a document is removed only after its name was typed", async () => {
  await page.getByRole("link", { name: "History" }).click();
  await shown(heading("Remove this document"));
  const name = (await page.getByRole("heading", { level: 1 }).innerText()).trim();
  const address = page.url();
  await button("Remove document").click();
  const field = page.getByLabel(/to confirm$/);
  await eventually(() => hasFocus(field), "the keyboard is in the field");
  await field.fill("something else");
  await button("Remove for good").click();
  await shown(page.getByText("This is not the name of the document. Nothing was removed."));
  await inspect("remove a document");
  await field.fill(name);
  await button("Remove for good").click();
  await page.waitForURL(SCREENS_URL + "/");
  await shown(heading("Documents"));
  await gone(page.getByRole("link", { name, exact: true }));
  await page.goto(address);
  await shown(heading("No such document"));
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
  const facts = page.getByRole("region", { name: "What happened in your library?" });
  await shown(facts.getByText("1 marked “Needs work”"));
  const methods = page.getByRole("table", { name: /^Ways to search/ });
  assert.equal(await methods.getByRole("row").count(), 6);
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

  // The decisions change while the text is open. Writing it again must not approve it.
  const approvals: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/issues")) approvals.push(request.url());
  });
  // As if someone else had decided about another place in the meantime.
  await page.evaluate(() => {
    const send = window.fetch;
    window.fetch = async (...request) => {
      const response = await send(...request);
      if (!response.url.endsWith("/issues/draft")) return response;
      const answer = (await response.json()) as { draft: { evidence: string } | null };
      if (!answer.draft) return Response.json(answer);
      window.fetch = send; // Only the next text.
      return Response.json({ ...answer, draft: { ...answer.draft, evidence: "f".repeat(64) } });
    };
  });
  for (let time = 1; time <= 2; time++) {
    await button(/^Not affected/, place).click();
    await gone(issue); // Nothing needs work now.
    await button(/^Needs work/, place).click();
    await button("Write it again", issue).click();
    await page.waitForTimeout(300);
    assert.deepEqual(approvals, [], "only the button for it approves a text");
    await shown(button("Approve and create on GitHub", issue));
  }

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
