"use client";

import { type ReactNode, useCallback, useState } from "react";

import { ALL_GROUPS, describe, type Group, groupOf, GROUPS, totals } from "@/lib/outcomes";
import { count } from "@/lib/text";
import type { Comparison, Judgement, Outcomes, Repositories, Row } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { ChangesBar } from "../changes-bar";
import { mayAffect } from "./affected/affected-code";
import { CodeSummary } from "./affected/code-summary";
import { AiSummary } from "./ai";
import { questionOf } from "./question";
import { arrange, isMoved, keyOf, renamedSections, titleOf } from "./arrange";
import { RowItem } from "./row-item";

const PAGE_SIZE = 200;

export function Rows(props: {
  sourceId: string;
  comparison: Comparison;
  oldName: string;
  newName: string;
  filter: string | null;
  onFilter: (filter: string) => void;
}) {
  const [limit, setLimit] = useState(PAGE_SIZE);
  // Answers given since the comparison was loaded, by the place in the earlier version.
  const [answers, setAnswers] = useState<Record<number, Judgement>>({});
  const [stopped, setStopped] = useState(props.comparison.model?.calls_left === 0);
  const repositories = useApi<Repositories>("/repositories");
  const [chosen, setChosen] = useState<string | null>(null);
  const repository = repositories.data?.items.find((item) => item.id === chosen) ?? repositories.data?.items[0] ?? null;
  const { rows, model, milliseconds } = props.comparison;
  const formats = new Set([props.comparison.old.source_format, props.comparison.new.source_format]);
  const outcomes: Outcomes = {};
  for (const row of rows) outcomes[row.outcome] = (outcomes[row.outcome] ?? 0) + 1;
  const groups = totals(outcomes);
  const changed = rows.length - groups.same;
  const filter = ALL_GROUPS.find((group) => group === props.filter) ?? null;
  const renamed = renamedSections(rows);
  const pieces = arrange(filter ? rows.filter((row) => groupOf(row) === filter) : rows, !filter, titleOf(rows, "new"));

  const answerTo = (row: Row) => row.judgement ?? answers[row.old[0]?.place ?? -1] ?? null;
  const askable = rows.filter((row) => row.can_ask);
  const addAnswer = useCallback(
    (place: number, answer: Judgement) => setAnswers((known) => ({ ...known, [place]: answer })),
    [],
  );
  const noteLimit = useCallback(() => setStopped(true), []);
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
      onAnswer={addAnswer}
      onLimit={noteLimit}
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
        {formats.has("word") && (
          <p className="quiet limits">
            Of a Word file, the text, tables, footnotes and text boxes are compared. Headers, footers, comments,
            automatic numbers, pictures, link addresses and formatting are not.
          </p>
        )}
        {formats.has("pdf") && (
          <p className="quiet limits">
            A PDF file only says where each letter stands, so its paragraphs and tables are worked out from that.
            Text repeated at the edge of the pages, comments, filled-in forms and pictures are not compared.
          </p>
        )}
      </section>
      {model && askable.length > 0 && (
        <AiSummary
          model={model}
          sourceId={props.sourceId}
          open={askable.filter((row) => !answerTo(row)).flatMap((row) => questionOf(props.comparison, row) ?? [])}
          total={askable.length}
          stopped={stopped}
          onAnswer={addAnswer}
          onLimit={noteLimit}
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
function Gap({ size, children }: { size: number; children: () => ReactNode }) {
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
