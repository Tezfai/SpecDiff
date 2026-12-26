"use client";

import { useContext, useId, useState } from "react";

import type {
  Assessment,
  Comparison,
  Difference,
  Excerpt,
  Format,
  Judgement,
  Link,
  ModelInUse,
  Outcome,
  Part,
  Passage,
  Repositories,
  Repository,
  Row,
} from "@/lib/api";
import { ALL_GROUPS, describe, type Group, groupOf, GROUPS, totals } from "@/lib/outcomes";
import { count, placeName, visible } from "@/lib/text";
import { useApi } from "@/lib/use-api";

import { ChangesBar } from "../changes-bar";
import { Failure } from "../failure";
import { AffectedCode, CodeSummary, mayAffect } from "./affected";
import { AiAnswer, AiSummary } from "./ai";
import { Formats, Quoted } from "./quoted";

const PAGE_SIZE = 200;

// The second text says whether the row is a fact or a suggestion.
const KINDS: Record<Outcome, [string, string]> = {
  uncertain: ["Possible match", "Please check"],
  unclear: ["Check wording", "Rules cannot tell"],
  material: ["Changed meaning", "Concluded by rules"],
  added: ["Added", "No earlier match found"],
  removed: ["Removed", "No later match found"],
  split: ["Split", "Suggested match"],
  merge: ["Merged", "Suggested match"],
  reworded: ["Reworded", "Same meaning by rules"],
  details: ["Same words", ""],
  same: ["Unchanged", "Equal text"],
};
const DETAILS = {
  label: "New label",
  title: "New title",
  place: "Moved to another section",
  markup: "Different link or format",
};

function basis(row: Row): string {
  return row.outcome === "details"
    ? row.details.map((detail) => DETAILS[detail]).join(", ")
    : KINDS[row.outcome][1];
}

function nameOf(passage: Passage, format: Format): string {
  return visible(passage.label ?? `text in ${placeName(format, passage.line_start)}`);
}

/** The headings above a row. The title of the document is above every row, so it is left out. */
function sectionOf(row: Row, title: string | undefined): string {
  const path = (row.new[0] ?? row.old[0])?.heading_path ?? [];
  return (path[0] === title ? path.slice(1) : path).map(visible).join(" / ");
}

function titleOf(rows: Row[], side: "old" | "new"): string | undefined {
  const tops = new Set(rows.flatMap((row) => row[side].map((item) => item.heading_path[0])));
  tops.delete(undefined); // Text above the title.
  return tops.size === 1 ? [...tops][0] : undefined;
}

type Piece =
  | { kind: "section"; title: string; key: string }
  | { kind: "gap"; rows: Row[]; key: string }
  | { kind: "row"; row: Row; key: string };

const keyOf = (row: Row) =>
  [row.old, row.new].map((side) => side.map((item) => item.place).join("+")).join(" ");

/** Put the document's own headings above its rows, and fold unchanged text between changes. */
function arrange(rows: Row[], fold: boolean, title: string | undefined): Piece[] {
  const pieces: Piece[] = [];
  let section: string | null = "";
  let gap: Row[] = [];
  const closeGap = () => {
    if (gap[0]) pieces.push({ kind: "gap", rows: gap, key: `gap ${keyOf(gap[0])}` });
    gap = [];
  };
  for (const row of rows) {
    if (fold && row.outcome === "same") {
      gap.push(row);
      continue;
    }
    closeGap();
    const key = keyOf(row);
    if ([...row.old, ...row.new].some((item) => item.kind === "heading")) {
      section = null; // A heading starts a section of its own.
      pieces.push({ kind: "row", row, key });
      continue;
    }
    const name = sectionOf(row, title);
    if (name !== section) pieces.push({ kind: "section", title: name, key: `section ${key}` });
    section = name;
    pieces.push({ kind: "row", row, key });
  }
  closeGap();
  return pieces;
}

export function Rows(props: {
  sourceId: string;
  comparison: Comparison;
  oldName: string;
  newName: string;
  filter: string | null;
  onFilter: (filter: string) => void;
}) {
  const [limit, setLimit] = useState(PAGE_SIZE);
  // Answers given since the comparison was loaded, by the position in the earlier version.
  const [answers, setAnswers] = useState<Record<number, Judgement>>({});
  const [stopped, setStopped] = useState(props.comparison.model?.calls_left === 0);
  const repositories = useApi<Repositories>("/repositories");
  const [chosen, setChosen] = useState<string | null>(null);
  const repository = repositories.data?.items.find((item) => item.id === chosen) ?? repositories.data?.items[0] ?? null;
  const { rows, model, milliseconds } = props.comparison;
  const outcomes: Partial<Record<Outcome, number>> = {};
  for (const row of rows) outcomes[row.outcome] = (outcomes[row.outcome] ?? 0) + 1;
  const groups = totals(outcomes);
  const changed = rows.length - groups.same;
  const filter = ALL_GROUPS.find((group) => group === props.filter) ?? null;
  const renamed = new Set(rows.filter(isHeadingPair).map(({ old, new: later }) => sections(old, later)));
  const pieces = arrange(filter ? rows.filter((row) => groupOf(row) === filter) : rows, !filter, titleOf(rows, "new"));

  const answerTo = (row: Row) => row.judgement ?? answers[row.old[0]?.position ?? -1] ?? null;
  const askable = rows.filter((row) => row.can_ask);
  const choose = (group: Group | null) => {
    setLimit(PAGE_SIZE);
    props.onFilter(group ?? "changes");
  };
  const item = (row: Row) => (
    <RowItem
      key={keyOf(row)}
      row={row}
      comparison={props.comparison}
      oldName={props.oldName}
      newName={props.newName}
      sourceId={props.sourceId}
      repository={repository}
      checker={repositories.data?.checker ?? null}
      isMoved={isMoved(row, renamed)}
      answer={answerTo(row)}
      onAnswer={(position, answer) => setAnswers((known) => ({ ...known, [position]: answer }))}
      onLimit={() => setStopped(true)}
    />
  );

  return (
    <>
      <section className="summary" aria-label="Summary">
        <h2>
          {rows.length === 0
            ? "No text was found in either version"
            : changed === 0
              ? "These versions have the same text"
              : describe(groups)}
        </h2>
        <ChangesBar groups={groups} most={0} />
        <div className="filters" role="group" aria-label="Show">
          <button type="button" aria-pressed={!filter} onClick={() => choose(null)}>
            All changes <span className="number">{changed.toLocaleString("en")}</span>
          </button>
          {ALL_GROUPS.map((group) => (
            <button
              key={group}
              type="button"
              aria-pressed={filter === group}
              onClick={() => choose(group)}
            >
              <span className={`swatch ${group}`} aria-hidden="true" />
              {GROUPS[group].label} <span className="number">{groups[group].toLocaleString("en")}</span>
            </button>
          ))}
        </div>
        <p className="quiet limits">
          Fixed rules compared all text of both versions in {milliseconds.toLocaleString("en")} ms.{" "}
          {model || repositories.data?.checker ? "AI is used only when you press “Ask AI”." : "No AI is used."} Quoted words are exact.
          Matches, “Changed meaning” and “Reworded” are conclusions, so check them.
        </p>
        {(props.comparison.old.source_format === "word" || props.comparison.new.source_format === "word") && (
          <p className="quiet limits">
            Of a Word file, the text, tables, footnotes and text boxes are compared. Headers, footers, comments,
            automatic numbers, pictures, link addresses and formatting are not.
          </p>
        )}
      </section>
      {model && askable.length > 0 && (
        <AiSummary
          model={model}
          answered={askable.filter(answerTo).length}
          total={askable.length}
          stopped={stopped}
        />
      )}
      {rows.some(mayAffect) && (
        <CodeSummary
          repositories={repositories.data?.items}
          model={repositories.data?.meaning ?? null}
          checker={repositories.data?.checker ?? null}
          error={repositories.error}
          retry={repositories.reload}
          chosen={repository}
          onChoose={setChosen}
        />
      )}
      <p className="hidden" role="status">
        {count(filter ? groups[filter] : changed, "row")} shown
      </p>
      {pieces.length === 0 ? (
        rows.length > 0 && <p className="empty">Nothing here. Choose another filter.</p>
      ) : (
        <>
          <div className="columns" aria-hidden="true">
            <span />
            <span>
              <span className="swatch removed" /> Earlier: {props.oldName}
            </span>
            <span>
              <span className="swatch added" /> Later: {props.newName}
            </span>
          </div>
          <ul className="rows">
            {pieces.slice(0, limit).map((piece) =>
              piece.kind === "row" ? (
                item(piece.row)
              ) : piece.kind === "gap" ? (
                <Gap key={piece.key} size={piece.rows.length}>
                  {() => piece.rows.map(item)}
                </Gap>
              ) : (
                <li key={piece.key} className="section">
                  <h2>{piece.title || "Before the first section"}</h2>
                </li>
              ),
            )}
          </ul>
          {pieces.length > limit && (
            <button type="button" onClick={() => setLimit(limit + PAGE_SIZE)}>
              Show more
            </button>
          )}
        </>
      )}
    </>
  );
}

/** Unchanged text between two changes, shown only when asked for. */
function Gap({ size, children }: { size: number; children: () => React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <li className="gap">
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Hide" : "Show"} {count(size, "unchanged passage")}
        </button>
      </li>
      {open && children()}
    </>
  );
}

function RowItem(props: {
  row: Row;
  comparison: Comparison;
  oldName: string;
  newName: string;
  sourceId: string;
  repository: Repository | null;
  checker: ModelInUse | null;
  isMoved: boolean;
  answer: Judgement | null;
  onAnswer: (position: number, answer: Judgement) => void;
  onLimit: () => void;
}) {
  const { row, comparison } = props;
  const [open, setOpen] = useState(false);
  const id = useId();
  const [first, second] = [row.old[0]?.position ?? null, row.new[0]?.position ?? null];
  const formats = useContext(Formats);
  const side = row.new.length ? "new" : "old";
  const name = row[side].map((passage) => nameOf(passage, formats[side])).join(" and ");
  return (
    <li className={`row ${groupOf(row)}`}>
      <div className="relation">
        <div>
          <p className="kind">
            <span className={`swatch ${groupOf(row)}`} aria-hidden="true" />
            {KINDS[row.outcome][0]}
          </p>
          <p className="quiet">{basis(row)}</p>
        </div>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          aria-label={`${open ? "Hide" : "Show"} evidence for ${name}`}
          onClick={() => setOpen(!open)}
        >
          {open ? "Hide evidence" : "Show evidence"}
        </button>
      </div>
      <Side side="Earlier" passages={row.old} parts={row.old_parts} moved={props.isMoved} />
      <Side side="Later" passages={row.new} parts={row.new_parts} moved={props.isMoved} />
      {row.assessment && !row.same_text && <Changes assessment={row.assessment} />}
      {comparison.model && row.can_ask && first !== null && second !== null && (
        <AiAnswer
          model={comparison.model}
          name={name}
          sourceId={props.sourceId}
          question={{
            old: comparison.old.id,
            new: comparison.new.id,
            old_position: first,
            new_position: second,
          }}
          answer={props.answer}
          onAnswer={props.onAnswer}
          onLimit={props.onLimit}
        />
      )}
      {props.repository && mayAffect(row) && (
        <AffectedCode
          key={props.repository.id}
          sourceId={props.sourceId}
          comparison={comparison}
          row={row}
          name={name}
          repository={props.repository}
          checker={props.checker}
        />
      )}
      {row.old.length === 1 && row.new.length === 1 && !row.same_text && !row.old_parts && (
        <p className="quiet detail">These texts are too long to mark the words that differ.</p>
      )}
      <div id={id} hidden={!open} className="sources">
        {open && !row.same_text && row.old[0] && row.new[0] && <Reasons row={row} />}
        {open &&
          (["old", "new"] as const).map((side) => (
            <div key={side}>
              {row[side].map((passage) => (
                <SourceView
                  key={passage.place}
                  version={comparison[side].id}
                  name={side === "old" ? props.oldName : props.newName}
                  passage={passage}
                  side={side}
                />
              ))}
            </div>
          ))}
      </div>
    </li>
  );
}

function Changes({ assessment }: { assessment: Assessment }) {
  const { verdict, differences, explained } = assessment;
  if (differences.length === 0) return null;
  return (
    <div className="detail">
      <ul className="changes" aria-label="What changed">
        {differences.map((item, index) => (
          <li key={index}>
            <span className="change">{changeName(item)}</span>
            <span>
              {item.old && <Quoted quote={item.old} side="old" marked={item.material} />}
              {item.old && item.new && (
                <>
                  <span aria-hidden="true"> → </span>
                  <span className="hidden"> to </span>
                </>
              )}
              {item.new && <Quoted quote={item.new} side="new" marked={item.material} />}
            </span>
          </li>
        ))}
      </ul>
      {verdict === "material" && !explained && (
        <p className="quiet">Other words changed too. The rules cannot tell what they mean.</p>
      )}
    </div>
  );
}

function changeName({ kind, old, new: later, material, direction }: Difference): string {
  if (!material) return kind === "amount" ? "Same amount" : "Same strength";
  const step = !old ? "added" : !later ? "removed" : "changed";
  switch (kind) {
    case "amount":
      return `Amount ${direction ?? step}`;
    case "strength":
      return `Obligation ${direction ?? step}`;
    case "negation":
      return "“Not” added or removed";
    default:
      return `${kind.charAt(0).toUpperCase()}${kind.slice(1)} ${step}`;
  }
}

function Reasons({ row }: { row: Row }) {
  const formats = useContext(Formats);
  const percent = (value: number | null) =>
    value === null ? "Nothing to compare" : `${Math.round(value * 100)}%`;
  const label = (link: Link) =>
    link.signals.label === null ? "Nothing to compare" : link.signals.label ? "Yes" : "No";
  return (
    <section className="reasons">
      <h3>Why these were matched</h3>
      {row.links.length === 0 && <p>Most of the text right below these two headings belongs together.</p>}
      {row.links.map((link) => {
        const before = row.old.find((item) => item.place === link.old);
        const after = row.new.find((item) => item.place === link.new);
        return (
          <div key={`${link.old} ${link.new}`}>
            {row.links.length > 1 && before && after && (
              <h4>
                {nameOf(before, formats.old)} and {nameOf(after, formats.new)}
              </h4>
            )}
            <dl>
              <div>
                <dt>Shared words</dt>
                <dd>{percent(link.signals.words)}</dd>
              </div>
              <div>
                <dt>Similar surroundings</dt>
                <dd>{percent(link.signals.context)}</dd>
              </div>
              <div>
                <dt>Shared amounts</dt>
                <dd>{percent(link.signals.values)}</dd>
              </div>
              <div>
                <dt>Same label</dt>
                <dd>{label(link)}</dd>
              </div>
            </dl>
          </div>
        );
      })}
      {row.links.length > 0 && (
        <p className="quiet">Rare words count more. These numbers are not the chance that a match is right.</p>
      )}
    </section>
  );
}

const isHeadingPair = (row: Row) => row.old[0]?.kind === "heading" && row.new[0] !== undefined;
const sections = (old: Passage[], later: Passage[]) => JSON.stringify([old[0]?.text, later[0]?.text]);

/** Whether the two sides are in different sections, so that each must name its own. */
function isMoved(row: Row, renamed: Set<string>): boolean {
  const all = new Set([...row.old, ...row.new].map((passage) => passage.heading_path.at(-1)));
  const places = [row.old, row.new].map((side) => side[0]?.heading_path.at(-1));
  return all.size > 1 && !(all.size === 2 && renamed.has(JSON.stringify(places)));
}

function Side(props: {
  side: "Earlier" | "Later";
  passages: Passage[];
  parts: Part[] | null;
  moved: boolean;
}) {
  const Changed = props.side === "Earlier" ? "del" : "ins";
  if (props.passages.length === 0) {
    return (
      <div className="side missing">
        <p>No match in the {props.side.toLowerCase()} version</p>
      </div>
    );
  }
  return (
    <div className="side">
      <span className="which">{props.side}</span>
      {props.passages.map((passage) => (
        <div key={passage.place} className={passage.kind === "heading" ? "passage title" : "passage"}>
          {passage.label && (
            <h3>
              {visible(passage.label)}
              {passage.title && <span> {visible(passage.title)}</span>}
            </h3>
          )}
          {!passage.label && passage.title && <h3>{visible(passage.title)}</h3>}
          <p className="text">
            {props.parts
              ? props.parts.map((part, index) =>
                  part.changed ? (
                    <Changed key={index}>{visible(part.text)}</Changed>
                  ) : (
                    <span key={index}>{visible(part.text)}</span>
                  ),
                )
              : visible(passage.text)}
          </p>
          {props.moved && passage.heading_path.length > 0 && (
            <p className="quiet">In {passage.heading_path.map(visible).join(" / ")}</p>
          )}
        </div>
      ))}
    </div>
  );
}

function SourceView(props: {
  version: string;
  name: string;
  passage: Passage;
  side: "old" | "new";
}) {
  const { line_start: first, line_end: last, position } = props.passage;
  const { data, error, reload } = useApi<Excerpt>(
    position === null
      ? `/versions/${props.version}/lines?first=${first}&last=${last}`
      : `/versions/${props.version}/requirements/${position}/source`,
  );
  const place = `${props.name}, ${placeName(useContext(Formats)[props.side], first, last)}`;
  return (
    <figure className={`source ${props.side}`}>
      <figcaption>{place}</figcaption>
      {error ? (
        <Failure message={error} retry={reload} />
      ) : data ? (
        <SourceLines excerpt={data} label={`Source in the ${props.side === "old" ? "earlier" : "later"} version: ${place}`} />
      ) : (
        <p role="status">Loading source…</p>
      )}
    </figure>
  );
}

function SourceLines({ excerpt, label }: { excerpt: Excerpt; label: string }) {
  const lines: Part[][] = [[]];
  for (const [text, changed] of [
    [excerpt.before, false],
    [excerpt.text, true],
    [excerpt.after, false],
  ] as const) {
    text.split(/\r\n|\r|\n/).forEach((piece, index) => {
      if (index > 0) lines.push([]);
      if (piece) lines.at(-1)?.push({ text: piece, changed });
    });
  }
  return (
    <pre tabIndex={0} role="region" aria-label={label}>
      {lines.map((parts, index) => (
        <code key={index}>
          <span className="line">{excerpt.first_line + index}</span>
          <span>
            {parts.map((part, position) =>
              part.changed ? (
                <mark key={position}>{visible(part.text)}</mark>
              ) : (
                <span key={position}>{visible(part.text)}</span>
              ),
            )}
            {"\n"}
          </span>
        </code>
      ))}
    </pre>
  );
}
