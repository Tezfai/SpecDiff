/**
 * The demo, in 17 steps: from two versions of a requirement to one issue, with the made-up product
 * LedgerLite. Run it with `scripts/check_screens.py --demo`, with `--watch` to see it happen,
 * or with `--record FILE` to get a video.
 */

import assert from "node:assert/strict";
import { createHmac, randomUUID } from "node:crypto";

import { button, choose, eventually, gone, heading, openPage, page, picture, problems, row, shown, spec, test } from "./browser.ts";

const { SCREENS_URL = "", SIGN_IN_API_URL = "", WEBHOOK_SECRET = "", COMMIT = "" } = process.env;
const REPOSITORY = "acme/ledgerlite";

const change = () => row("15 minutes of inactivity");
const place = (path: string) => change().locator("ol > li").filter({ hasText: path }).first();
let approval = { address: "", body: "" }; // What the browser sent when the issue was approved.

test("1. Open the project", async () => {
  await openPage(SIGN_IN_API_URL);
  await page.goto(SCREENS_URL);
  await page.getByRole("link", { name: "Sign in with GitHub" }).click();
  await page.getByRole("link", { name: "Continue as Ada" }).click();
  await shown(heading("Documents"));
  await page.getByRole("link", { name: "Repositories" }).click();
  await page.getByLabel("Repository on GitHub", { exact: true }).fill(REPOSITORY);
  await button("Add repository").click();
  await shown(page.getByRole("row", { name: /acme\/ledgerlite/ }).getByText("5 files"));
  await picture("demo-01-project");
});

test("2. Show version 1 and version 2 of the security requirements", async () => {
  await page.getByRole("link", { name: "Documents" }).first().click();
  await choose(spec("security-v1.md"));
  await page.getByLabel("Name of the new document").fill("Security Requirements");
  await button("Save document").click();
  await shown(page.getByText("Saved as Security Requirements."));
  await choose(spec("security-v2.md"));
  await shown(page.getByText("This looks like a new version of “Security Requirements”."));
  await picture("demo-02-versions");
});

test("3. Run the comparison", async () => {
  await button("Save and show changes").click();
  await page.waitForURL(/\/compare\?/);
  await shown(change());
  await picture("demo-03-comparison");
});

test("4. SEC-017 became SEC-031", async () => {
  await shown(change().getByRole("heading", { name: "SEC-017" }));
  await shown(change().getByRole("heading", { name: "SEC-031" }));
  await shown(change().getByText("In LedgerLite Security Requirements / 4 Session management"));
});

test("5. The obligation, the time and a new rule changed", async () => {
  await shown(change().getByText("Changed meaning"));
  for (const [name, before, after] of [
    ["Obligation stronger", "should", "shall"],
    ["Amount lower", "60 minutes", "15 minutes"],
  ] as const) {
    const item = change().getByRole("listitem").filter({ hasText: name });
    await shown(item.getByText(before));
    await shown(item.getByText(after));
  }
  await shown(change().locator("ins").filter({ hasText: "Refresh tokens shall" }).first());
  await change().scrollIntoViewIfNeeded();
  await picture("demo-05-change");
});

test("6. Open what the change may affect", async () => {
  await button(/^Find affected code/, change()).click();
  await shown(place("app/auth/session.py"));
});

const LINES = [
  ["app/auth/session.py", 6, "IDLE_TIMEOUT_SECONDS = 3600"],
  ["tests/test_session_expiry.py", 13, "assert idle_timeout == 3600"],
  ["docs/security-controls.md", 5, "Users are signed out after 60 minutes without activity."],
] as const;

test("7. The outdated lines are listed", async () => {
  for (const [path, number, text] of LINES) {
    const line = place(path).locator("pre code").filter({ hasText: text });
    assert.equal(await line.locator(".line").innerText(), String(number), path);
  }
  await place(LINES[0][0]).scrollIntoViewIfNeeded();
  await picture("demo-07-places");
});

test("8. Every quote opens its exact source", async () => {
  for (const [path, number, text] of LINES) {
    await button(/^Show lines/, place(path)).click();
    const line = place(path).locator("pre code").filter({ hasText: text });
    assert.equal(await line.locator(".line").innerText(), String(number), path);
    assert.ok(await line.locator("mark").count(), `${path} is marked`);
  }
  await button(/^Show evidence/, change()).click();
  await shown(change().getByText(/security-v1\.md, lines 17 to 18/));
  await shown(change().getByText(/security-v2\.md, lines 51 to 53/));
  await picture("demo-08-source");
});

test("9. Reject a weak suggestion", async () => {
  const weak = place("app/auth/session_report.py");
  await button(/^Not affected/, weak).click();
  await shown(weak.getByText("Decided by Ada"));
});

test("10. Correct a relationship", async () => {
  const [path] = LINES[1];
  await button(/^Related/, place(path)).click();
  const kinds = change().getByRole("group", { name: `What ${path} does for this requirement` });
  const linked = change().locator(".linked li").filter({ hasText: path });
  await button(/^Builds it/, kinds).click();
  await shown(linked.getByText("builds this requirement."));
  await button(/^Tests it/, kinds).click();
  await shown(linked.getByText("tests this requirement."));
  await gone(linked.getByText("builds this requirement."));
  await kinds.scrollIntoViewIfNeeded();
  await picture("demo-10-relationship");
});

test("11. Approve the real findings", async () => {
  for (const [path] of LINES) {
    await button(/^Needs work/, place(path)).click();
    await shown(place(path).getByText("Decided by Ada"));
  }
  await shown(change().getByText("Decided: 4 of"));
});

test("12. Open the text for an issue", async () => {
  await button("Write an issue", change()).click();
  // This is faster than a person, so the last decision may arrive now. Then SpecDiff asks to write it again.
  const again = button("Write it again", change());
  let text = "";
  await eventually(async () => {
    if (await again.isVisible()) await again.click();
    text = await change().getByLabel("Text").inputValue();
    return LINES.every(([path]) => text.includes(path));
  }, "every place that needs work is in the text");
  assert.ok(!text.includes("session_report.py"), "a rejected file is not in the issue");
  assert.ok(text.includes(COMMIT), "the lines are linked at one commit");
  await change().getByLabel("Title").scrollIntoViewIfNeeded();
  await picture("demo-12-draft");
});

test("13. Approve it", async () => {
  const sent = page.waitForRequest((request) => request.method() === "POST" && request.url().endsWith("/issues"));
  await button("Approve and create on GitHub", change()).click();
  const request = await sent;
  approval = { address: new URL(request.url()).pathname, body: request.postData() ?? "" };
});

const issues = () => change().getByRole("link", { name: /^Issue \d+:/ });

test("14. The issue is created once", async () => {
  await shown(change().getByRole("link", { name: /^Issue 1:/ }));
  await shown(change().getByText("Approved by Ada"));
  assert.equal(await issues().count(), 1);
  await issues().scrollIntoViewIfNeeded();
  await picture("demo-14-issue");
});

test("15. Repeating a message or the approval creates nothing new", async () => {
  const message = JSON.stringify({
    ref: "refs/heads/main",
    after: COMMIT,
    deleted: false,
    repository: { id: 4713, default_branch: "main" },
  });
  const headers = {
    "Content-Type": "application/json",
    "X-GitHub-Event": "push",
    "X-GitHub-Delivery": randomUUID(),
    "X-Hub-Signature-256": `sha256=${createHmac("sha256", WEBHOOK_SECRET).update(message).digest("hex")}`,
  };
  const results: unknown[] = [];
  for (let time = 0; time < 3; time++) {
    const answer = await fetch(`${SIGN_IN_API_URL}/api/github/webhook`, { method: "POST", headers, body: message });
    results.push(((await answer.json()) as { result: string }).result);
  }
  assert.deepEqual(results, ["accepted", "repeated", "repeated"]);

  const statuses = await page.evaluate(async ({ address, body }) => {
    const again = () => fetch(address, { method: "POST", headers: { "Content-Type": "application/json" }, body });
    return (await Promise.all([again(), again(), again()])).map((answer) => answer.status);
  }, approval);
  console.log(`Repeated approvals were answered with ${statuses.join(", ")}.`);
  assert.ok(statuses.every((status) => status < 500), statuses.join(", "));
  await page.reload();
  await button(/^Find affected code/, change()).click();
  await shown(change().getByRole("link", { name: /^Issue 1:/ }));
  assert.equal(await issues().count(), 1);
  assert.equal(await button("Write an issue", change()).count(), 0);
  await issues().scrollIntoViewIfNeeded();
  await picture("demo-15-repeated");
  // `check_screens.py` also counts the issues at the made-up GitHub after the last step.
});

test("16. Open the metrics", async () => {
  await page.getByRole("link", { name: "Metrics" }).click();
  await shown(heading("Metrics"));
  const facts = page.getByRole("region", { name: "What happened in your library?" });
  await shown(facts.getByText("3 marked “Needs work”"));
  await shown(facts.getByText("1 created on GitHub"));
});

test("17. Measured quality, time and cost are shown", async () => {
  const methods = page.getByRole("table", { name: /^Ways to search/ });
  for (const column of ["In the first 10", "Time", "Cost"]) {
    await shown(methods.getByRole("columnheader", { name: column, exact: true }));
  }
  await shown(heading("What does the AI cost?"));
  await methods.scrollIntoViewIfNeeded();
  await picture("demo-17-metrics");
  assert.deepEqual(problems, []);
});
