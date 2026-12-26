"use client";

import { type ReactNode, useEffect, useId, useRef, useState } from "react";

import {
  type Affected,
  checkPiece,
  type Comparison,
  decideLink,
  type FileLink,
  type Finding,
  type Found,
  type Links,
  messageOf,
  type ModelInUse,
  type Outcome,
  type Repository,
  type Row,
  type RowInCode,
} from "@/lib/api";
import { count, formatDay, visible } from "@/lib/text";
import { useApi } from "@/lib/use-api";

import { Failure } from "../failure";

const SHOWN = 10;
const FIRST_LINES = 6;
const OUTCOMES = new Set<Outcome>(["material", "unclear", "uncertain", "added", "removed", "split", "merge"]);

/** Whether the meaning may have changed, so that code may need work. A heading says too little. */
export function mayAffect(row: Row): boolean {
  return OUTCOMES.has(row.outcome) && [...row.old, ...row.new].every((item) => item.kind !== "heading");
}

/** Says which code is searched, or how to add some. */
export function CodeSummary(props: {
  repositories: Repository[] | undefined;
  model: ModelInUse | null;
  checker: ModelInUse | null;
  error: string | undefined;
  retry: () => void;
  chosen: Repository | null;
  onChoose: (id: string) => void;
}) {
  const { repositories, model, checker, chosen } = props;
  if (props.error) return <Failure message={props.error} retry={props.retry} />;
  if (!repositories) return null;
  if (!chosen) {
    return (
      <div className="notice">
        <p>
          SpecDiff can also look for code, tests and documents that a change may affect. Add a Git repository
          once, from the SpecDiff folder:
        </p>
        <p>
          <code className="command">python -m uv run --project backend python scripts/add_repository.py FOLDER</code>
        </p>
      </div>
    );
  }
  return (
    <div className="notice code-choice">
      {repositories.length > 1 ? (
        <label>
          Code to search
          <select value={chosen.id} onChange={(event) => props.onChoose(event.target.value)}>
            {repositories.map((item) => (
              <option key={item.id} value={item.id}>
                {visible(item.name)}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <p>
          Code to search: <strong>{visible(chosen.name)}</strong>
        </p>
      )}
      <p className="quiet">
        Commit {chosen.commit_sha.slice(0, 10)}, {count(chosen.file_count, "file")}
        {chosen.skipped_count > 0 && `, ${chosen.skipped_count.toLocaleString("en")} more could not be read as text`}.
        Newer commits are searched after you add them.
      </p>
      {model && !model.is_local && (
        <p className="quiet">
          “Find affected code” sends the words of that change to {model.provider} ({model.model}).
        </p>
      )}
      {checker && (
        <p className="quiet">
          {checker.is_local
            ? "Test mode: “Ask AI” beside a file gives a made-up answer and sends nothing."
            : `“Ask AI” beside a file sends the change and up to 40 lines of that file to ${checker.provider} (${checker.model}). This costs money.`}
        </p>
      )}
    </div>
  );
}

export function AffectedCode(props: {
  sourceId: string;
  comparison: Comparison;
  row: Row;
  name: string;
  repository: Repository;
  checker: ModelInUse | null;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="detail">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        aria-label={`${open ? "Hide code" : "Find affected code"} for ${props.name}`}
        onClick={() => setOpen(!open)}
      >
        {open ? "Hide code" : "Find affected code"}
      </button>
      <div id={id} hidden={!open}>
        {open && <Results {...props} />}
      </div>
    </div>
  );
}

type State = "approved" | "rejected" | "withdrawn";

const holds = (link: FileLink) => !link.requirement_changed && !link.file_changed && !link.file_missing;

function Results({ sourceId, comparison, row, repository, checker }: Parameters<typeof AffectedCode>[0]) {
  const [all, setAll] = useState(false);
  const [saved, setSaved] = useState<{ links: Links; message: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // Answers since the search, by piece.
  const [findings, setFindings] = useState<Record<string, Finding>>({});
  const top = useRef<HTMLParagraphElement>(null);
  const body: RowInCode = {
    old: comparison.old.id,
    new: comparison.new.id,
    old_places: row.old.map((item) => item.place),
    new_places: row.new.map((item) => item.place),
    repository: repository.id,
  };
  const { data, error, reload } = useApi<Affected>(`/sources/${sourceId}/affected`, { body, keep: true });

  if (error) return <Failure message={error} retry={reload} />;
  if (!data) return <p role="status">Searching {visible(repository.name)}…</p>;

  const links = saved?.links ?? data.links;
  const linked = links.files.filter((link) => link.state === "approved");
  const unrelated = links.files.filter((link) => link.state === "rejected" && holds(link));
  const results = data.results.filter((item) => !unrelated.some((link) => link.file_id === item.file_id));
  const more = results.length - SHOWN;

  async function decide(file: { file_id: string; path: string }, state: State, isGone = false) {
    if (saving) return;
    setSaving(true);
    setProblem(null);
    setSaved((earlier) => earlier && { ...earlier, message: "" });
    try {
      const answer = await decideLink(sourceId, body, file.file_id, state);
      setSaved({ links: answer, message: `${visible(file.path)}: ${SAID[state]}.` });
      // The pressed button disappears, so the keyboard continues from the message.
      if (isGone) top.current?.focus();
      if (state === "withdrawn") reload(); // Places of a hidden file were not in the first answer.
    } catch (failure) {
      setProblem(messageOf(failure));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="affected" aria-label="Code that may be affected">
      <p role="status" ref={top} tabIndex={-1}>
        {saved?.message && <span className="saved">{saved.message} </span>}
        {results.length === 0 ? (
          <>
            Nothing {unrelated.length > 0 && "else "}in {visible(repository.name)} looks related. This does not prove
            that nothing is affected.
          </>
        ) : (
          <>
            <strong>{count(results.length, "place")} to check</strong>, the closest first. These share words
            {data.meaning?.used ? ", amounts or meaning" : " or amounts"} with the requirement. Some will not be
            affected, and some affected places can be missing.
          </>
        )}
      </p>
      {problem && (
        <p className="notice error" role="alert">
          Not saved: {problem}
        </p>
      )}
      <p className="quiet">
        {data.clues.length > 0 && <>Looked for: {data.clues.map(visible).join(", ")}. </>}
        {data.meaning && <MeaningNote meaning={data.meaning} />}
      </p>
      {data.checks_left === 0 && (
        <p className="quiet">
          The limit of AI questions about files is reached for this comparison, so check the rest yourself.
        </p>
      )}
      {!links.can_link && (
        <p className="quiet">
          Files cannot be linked to this text, because it is not a requirement. A requirement has a word such as “shall”
          or “must”.
        </p>
      )}
      {linked.length > 0 && (
        <FileList title="Linked files" files={linked}>
          {(link) => (
            <>
              {!holds(link) && !link.file_missing && (
                <Decide label="Still related" link={link} saving={saving} onPress={() => decide(link, "approved", true)} />
              )}
              <Decide label="Remove link" link={link} saving={saving} onPress={() => decide(link, "withdrawn", true)} />
            </>
          )}
        </FileList>
      )}
      <ol>
        {results.slice(0, all ? undefined : SHOWN).map((item) => {
          const link = links.files.find((other) => other.file_id === item.file_id);
          const isLinked = link?.state === "approved" && holds(link);
          return (
            <Place
              key={item.chunk_id}
              item={item}
              note={link?.state === "rejected" ? `Marked as not related before. ${changeSince(link)}` : null}
              finding={findings[item.chunk_id] ?? data.findings[item.chunk_id] ?? null}
              isTest={checker?.is_local ?? false}
              onAsk={
                checker &&
                (async () => {
                  const answer = await checkPiece(sourceId, body, item.chunk_id);
                  setFindings((earlier) => ({ ...earlier, [item.chunk_id]: answer }));
                })
              }
            >
              {links.can_link && (
                <>
                  <Decide
                    label={isLinked ? "Remove link" : "Related"}
                    link={item}
                    saving={saving}
                    onPress={() => decide(item, isLinked ? "withdrawn" : "approved")}
                  />
                  <Decide label="Not related" link={item} saving={saving} onPress={() => decide(item, "rejected", true)} />
                </>
              )}
            </Place>
          );
        })}
      </ol>
      {more > 0 && !all && (
        <button type="button" onClick={() => setAll(true)}>
          Show {more} more, less close
        </button>
      )}
      {unrelated.length > 0 && (
        <details>
          <summary>{count(unrelated.length, "file")} marked as not related</summary>
          <FileList files={unrelated}>
            {(link) => (
              <Decide label="Search again" link={link} saving={saving} onPress={() => decide(link, "withdrawn", true)} />
            )}
          </FileList>
        </details>
      )}
    </section>
  );
}

const SAID: Record<State, string> = {
  approved: "linked to this requirement",
  rejected: "marked as not related",
  withdrawn: "your decision was removed",
};

function changeSince(link: FileLink): string {
  if (link.file_missing) return "The file is no longer in the newest commit that was added.";
  if (link.requirement_changed && link.file_changed) return "The requirement and the file changed since. Check again.";
  if (link.requirement_changed) return "The requirement changed since. Check again.";
  return link.file_changed ? "The file changed since. Check again." : "";
}

function MeaningNote({ meaning }: { meaning: NonNullable<Affected["meaning"]> }) {
  const { coverage } = meaning;
  const missing = coverage.pieces - coverage.prepared - coverage.left_out;
  const model = meaning.provider === "simulated" ? "a simulated model, which only counts words" : meaning.model;
  return (
    <>
      {meaning.used ? <>Also searched by meaning, with {model}. </> : <>Only words were searched. {meaning.problem} </>}
      {missing > 0 && (
        <>
          {count(missing, "piece")} of {coverage.pieces.toLocaleString("en")} must still be prepared with{" "}
          <code className="command">scripts/prepare_search.py</code>.{" "}
        </>
      )}
      {coverage.left_out > 0 && (
        <>
          {count(coverage.left_out, "piece")} may hold a password or key, so no model received{" "}
          {coverage.left_out === 1 ? "it" : "them"}.
        </>
      )}
    </>
  );
}

function FileList(props: { title?: string; files: FileLink[]; children: (link: FileLink) => ReactNode }) {
  return (
    <div className="linked">
      {props.title && <h3>{props.title}</h3>}
      <ul>
        {props.files.map((link) => (
          <li key={link.path}>
            <p>
              <span className="path">{visible(link.path)}</span>{" "}
              <span className="quiet">
                Decided {formatDay(link.decided_at)}. {changeSince(link)}
              </span>
            </p>
            <div className="decisions">{props.children(link)}</div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Decide(props: { label: string; link: { path: string }; saving: boolean; onPress: () => void }) {
  return (
    <button
      type="button"
      className="small"
      aria-label={`${props.label}: ${visible(props.link.path)}`}
      aria-disabled={props.saving}
      onClick={props.onPress}
    >
      {props.label}
    </button>
  );
}

const IMPACTS: Record<Finding["impact"], string> = {
  likely: "AI thinks this needs work",
  possible: "AI thinks this may need work",
  none: "AI thinks this is not affected",
  uncertain: "AI cannot tell",
};

const REASONS: Record<Finding["reason"], string> = {
  states_earlier_rule: "it follows the earlier version",
  misses_new_rule: "something that the later version asks for is missing",
  still_correct: "it is still right",
  other_subject: "it is about something else",
  not_enough_text: "this part of the file shows too little",
};

function Answer({ finding, isTest }: { finding: Finding; isTest: boolean }) {
  return (
    <>
      <p>
        <strong>{IMPACTS[finding.impact]}</strong>: {REASONS[finding.reason]}.
      </p>
      {finding.evidence.length > 0 && (
        <ul className="evidence" aria-label="Lines the AI points to">
          {finding.evidence.map(({ line, before, text, after }) => (
            <li key={`${line} ${before.length}`}>
              <span className="quiet">Line {line}</span>
              <code>
                {visible(before.trimStart())}
                <mark>{visible(text)}</mark>
                {visible(after)}
              </code>
            </li>
          ))}
        </ul>
      )}
      <p className="quiet">
        {isTest
          ? "Made-up answer from test mode. No AI was used."
          : finding.impact === "uncertain"
            ? "A person needs to decide."
            : `${finding.evidence.length > 0 ? "The words are really in the file. " : ""}This is an opinion and can be wrong. Please check it.`}
      </p>
    </>
  );
}

function Place(props: {
  item: Found;
  note: string | null;
  finding: Finding | null;
  isTest: boolean;
  onAsk: (() => Promise<void>) | null;
  children: ReactNode;
}) {
  const { item, note, finding, onAsk } = props;
  const [whole, setWhole] = useState(false);
  const [busy, setBusy] = useState(false);
  const [asked, setAsked] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const answer = useRef<HTMLDivElement>(null);

  // The button that had the focus is gone now, so move the focus to what replaced it.
  useEffect(() => {
    if (asked && finding) answer.current?.focus();
  }, [asked, finding]);

  async function ask() {
    if (busy || !onAsk) return;
    setBusy(true);
    setProblem(null);
    try {
      await onAsk();
      setAsked(true);
    } catch (failure) {
      setProblem(messageOf(failure));
    } finally {
      setBusy(false);
    }
  }

  const telling = new Set(item.lines.map((line) => line.number));
  const isShared = item.in_text.length > 0 || item.in_path.length > 0;
  const text = item.text
    .replace(/(\r\n|\r|\n)$/, "")
    .split(/\r\n|\r|\n/)
    .map((line, index) => ({ number: item.line_start + index, text: line }));
  // Without a shared word there is no closest line, so show how the piece starts.
  const lines = whole ? text : isShared ? item.lines : text.slice(0, FIRST_LINES);
  const isAll = !isShared && text.length <= FIRST_LINES;
  const label = whole ? "Show less" : `Show lines ${item.line_start} to ${item.line_end}`;
  const place = `${visible(item.path)}, lines ${item.line_start} to ${item.line_end}`;
  return (
    <li className="source">
      <h3>{visible(item.path)}</h3>
      <p className="quiet">
        {item.in_text.length > 0 && <>Found in the text: {item.in_text.map(visible).join(", ")}. </>}
        {item.in_path.length > 0 && <>Found in the file name: {item.in_path.map(visible).join(", ")}. </>}
        {item.by_meaning && (isShared ? "Also close in meaning." : "Found only by its meaning.")}
      </p>
      {note && <p className="quiet">{note}</p>}
      {lines.length > 0 && (
        <pre
          tabIndex={0}
          role="region"
          aria-label={whole || isAll ? place : `${isShared ? "Closest" : "First"} lines of ${place}`}
        >
          {lines.map((line) => (
            <code key={line.number}>
              <span className="line">{line.number}</span>
              <span>
                {whole && telling.has(line.number) ? <mark>{visible(line.text)}</mark> : visible(line.text)}
                {"\n"}
              </span>
            </code>
          ))}
        </pre>
      )}
      {finding && (
        <div className="ai-answer" ref={answer} tabIndex={-1} role="group" aria-label={`AI answer about ${place}`}>
          <Answer finding={finding} isTest={props.isTest} />
        </div>
      )}
      {problem && (
        <p className="notice error" role="alert">
          {problem}
        </p>
      )}
      <div className="decisions">
        {onAsk && !finding && (
          <button
            type="button"
            className="small"
            aria-disabled={busy}
            aria-label={`${busy ? "Asking AI" : "Ask AI"} about ${place}`}
            onClick={ask}
          >
            {busy ? "Asking AI…" : "Ask AI"}
          </button>
        )}
        {!isAll && (
          <button
            type="button"
            className="small"
            aria-expanded={whole}
            aria-label={`${label} of ${visible(item.path)}`}
            onClick={() => setWhole(!whole)}
          >
            {label}
          </button>
        )}
        {props.children}
      </div>
    </li>
  );
}
