"use client";

import { useEffect, useRef, useState } from "react";

import { approveIssue } from "@/lib/api";
import { count, formatDay, visible } from "@/lib/text";
import type { Draft, IssueOnGitHub, Issues, RowInCode } from "@/lib/types";
import { useAction } from "@/lib/use-action";
import type { Loaded } from "@/lib/use-api";

import { Failure } from "../../failure";
import { useMayEdit } from "../../session";

const LOOK_EVERY = 1500; // Milliseconds.

/** Turn decisions into an issue: a text to edit, an approval, and what became of it on GitHub. */
export function IssuePanel(props: {
  sourceId: string;
  change: RowInCode;
  repository: string;
  loaded: Loaded<Issues>;
}) {
  const { sourceId, change, repository, loaded } = props;
  const { data, error, reload } = loaded;
  const [draft, setDraft] = useState<Draft | null>(null);
  const [copied, setCopied] = useState(false);
  const { busy, problem, run } = useAction();
  const copying = useAction();
  const mayEdit = useMayEdit();
  const title = useRef<HTMLInputElement>(null);
  const top = useRef<HTMLHeadingElement>(null);
  const isOpen = draft !== null;
  const isWaiting = data?.issues.some((item) => item.state === "waiting") ?? false;

  useEffect(() => {
    if (!isWaiting) return;
    const timer = setTimeout(reload, LOOK_EVERY);
    return () => clearTimeout(timer);
  }, [isWaiting, data, reload]);

  useEffect(() => {
    if (isOpen) title.current?.focus();
  }, [isOpen]);

  if (error) return <Failure message={error} retry={reload} />;
  if (!data || (!data.draft && data.issues.length === 0 && data.left_out === 0)) return null;

  const written = data.draft;
  // The same decisions become one issue, so there is nothing to write again.
  const isDone = data.issues.some((item) => item.evidence === written?.evidence && item.state !== "failed");
  const hasChanged = draft !== null && draft.evidence !== written?.evidence;

  function close() {
    setDraft(null);
    setCopied(false);
    top.current?.focus(); // The form disappears, so the keyboard continues from here.
  }

  async function approve(event: React.FormEvent) {
    event.preventDefault();
    if (!draft) return;
    const { title, body, evidence } = draft;
    if (await run(async () => void (await approveIssue(sourceId, change, { title, body, evidence })))) close();
    reload(); // Also after a refusal, because the reason may be that something changed.
  }

  return (
    <section className="issue" aria-label="Issue for this change">
      <h3 ref={top} tabIndex={-1}>
        Issue for this change
      </h3>
      <div role="status">
        {data.issues.map((item) => (
          <Created key={item.id} item={item} />
        ))}
      </div>
      {data.left_out > 0 && (
        <p className="quiet">
          {count(data.left_out, "place")} that needed work {data.left_out === 1 ? "is" : "are"} left out, because the
          file changed since the decision. Decide again to include {data.left_out === 1 ? "it" : "them"}.
        </p>
      )}
      {!draft && written && !isDone && (
        <button type="button" className="start" onClick={() => setDraft(written)}>
          {mayEdit ? "Write an issue" : "Show a text for an issue"}
        </button>
      )}
      {draft && (
        <form onSubmit={(event) => void approve(event)}>
          <label>
            Title
            <input
              ref={title}
              value={draft.title}
              maxLength={200}
              required
              pattern=".*\S.*"
              readOnly={draft.is_fixed || !mayEdit}
              onChange={(event) => setDraft({ ...draft, title: event.target.value })}
            />
          </label>
          <label>
            Text
            <textarea
              value={draft.body}
              rows={16}
              maxLength={60_000}
              required
              readOnly={draft.is_fixed || !mayEdit}
              onChange={(event) => setDraft({ ...draft, body: event.target.value })}
            />
          </label>
          {draft.is_fixed && (
            <p>GitHub may have received this text already, so it cannot be changed. SpecDiff looks there first.</p>
          )}
          {data.can_create && mayEdit ? (
            <p>
              {data.is_public ? (
                <>
                  <strong>Everyone can read this issue,</strong> because {visible(repository)} is public.
                </>
              ) : (
                <>Everyone who can open {visible(repository)} can read this issue.</>
              )}{" "}
              SpecDiff adds a last line that says that you approved it.
            </p>
          ) : (
            data.hint && <p className="quiet">{data.hint}</p>
          )}
          {hasChanged && (
            <p className="notice" role="alert">
              The decisions or files changed since this text was written.{" "}
              {written ? "Write it again to continue. Your changes to the text are then lost." : "No place needs work now."}
            </p>
          )}
          {problem && !hasChanged && (
            <p className="notice error" role="alert">
              Not approved: {problem}
            </p>
          )}
          {copying.problem && (
            <p className="notice error" role="alert">
              Not copied. Select the text and copy it yourself.
            </p>
          )}
          <div className="decisions">
            {/* The keys matter. Without them the browser gets one button for both, and the press on the first one
                goes on as a press on the second: it would approve a text that nobody has read. */}
            {hasChanged
              ? written && (
                  <button key="again" type="button" onClick={() => setDraft(written)}>
                    Write it again
                  </button>
                )
              : data.can_create &&
                mayEdit && (
                  <button key="approve" type="submit" className="primary" aria-disabled={busy}>
                    {busy ? "Approving…" : "Approve and create on GitHub"}
                  </button>
                )}
            <button
              type="button"
              onClick={() =>
                void copying.run(async () => {
                  await navigator.clipboard.writeText(`${draft.title}\n\n${draft.body}`);
                  setCopied(true);
                })
              }
            >
              Copy text
            </button>
            <button type="button" onClick={close}>
              Close
            </button>
            <span role="status" className="quiet">
              {copied && "Copied."}
            </span>
          </div>
        </form>
      )}
    </section>
  );
}

function Created({ item }: { item: IssueOnGitHub }) {
  const approved = `Approved by ${visible(item.approved_by)} on ${formatDay(item.approved_at)}.`;
  const name = visible(item.title);
  if (item.state === "created" && item.address) {
    return (
      <p>
        <a href={item.address}>
          Issue {item.number}: {name}
        </a>{" "}
        <span className="quiet">{approved}</span>
      </p>
    );
  }
  const text = item.is_overdue
    ? "Nothing is being sent right now. Check that the SpecDiff worker is running."
    : item.problem;
  return (
    <p>
      {name}: {item.state === "failed" ? <strong>not created.</strong> : "SpecDiff is creating it…"}{" "}
      {text && (
        <>
          {text} {item.state === "waiting" && !item.is_overdue && "SpecDiff tries again by itself. "}
        </>
      )}
      <span className="quiet">{approved}</span>
    </p>
  );
}
