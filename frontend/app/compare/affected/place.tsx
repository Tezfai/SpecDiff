"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";

import { visible } from "@/lib/text";
import type { Finding, Found, Review } from "@/lib/types";
import { useAction } from "@/lib/use-action";

import { useMayEdit } from "../../session";
import { Decide, VERDICTS } from "./decisions";
import { FindingText } from "./finding";

const FIRST_LINES = 6;

type Verdict = Review["verdict"] | "withdrawn";

/** One piece of a file: its lines, what the model said, and what a person decides about it. */
export function Place(props: {
  item: Found;
  note: string | null;
  finding: Finding | null;
  isWaiting: boolean; // Whether the server will ask, or is asking.
  unanswered: string | null; // Why asking gave no answer.
  isTest: boolean;
  verdict: Review["verdict"] | null;
  decidedBy: string | null;
  onReview: (verdict: Verdict) => Promise<void>;
  onAsk: (() => Promise<void>) | null;
  children: ReactNode;
}) {
  const { item, note, finding, isWaiting, unanswered, onAsk } = props;
  const [asked, setAsked] = useState(false);
  const asking = useAction();
  const reviewing = useAction();
  const mayEdit = useMayEdit();
  const choice = useRef<HTMLDivElement>(null);
  const answer = useRef<HTMLDivElement>(null);
  const place = `${visible(item.path)}, lines ${item.line_start} to ${item.line_end}`;
  const isShared = item.in_text.length > 0 || item.in_path.length > 0;

  // The button that had the focus is gone now, so move the focus to what replaced it. Only once: the
  // answers of other places arrive later, and they must not take the focus back.
  const isAnswered = finding !== null;
  useEffect(() => {
    if (asked && isAnswered) answer.current?.focus();
  }, [asked, isAnswered]);

  async function decide(verdict: Verdict) {
    if (verdict === props.verdict) return;
    const isSaved = await reviewing.run(() => props.onReview(verdict));
    // The pressed button disappears, so the keyboard continues from the choice.
    if (isSaved && verdict === "withdrawn") choice.current?.querySelector("button")?.focus();
  }

  return (
    <li className="source">
      <h3>{visible(item.path)}</h3>
      <p className="quiet">
        {item.in_text.length > 0 && <>Found in the text: {item.in_text.map(visible).join(", ")}. </>}
        {item.in_path.length > 0 && <>Found in the file name: {item.in_path.map(visible).join(", ")}. </>}
        {item.by_meaning && (isShared ? "Also close in meaning." : "Found only by its meaning.")}
      </p>
      {note && <p className="quiet">{note}</p>}
      <Lines item={item} place={place} isShared={isShared}>
        {isWaiting && !finding && <span className="quiet">Waiting for AI…</span>}
        {onAsk && !finding && !isWaiting && (
          <button
            type="button"
            className="small"
            aria-disabled={asking.busy}
            aria-label={`${asking.busy ? "Asking AI" : "Ask AI"} about ${place}`}
            onClick={() =>
              asking.run(async () => {
                await onAsk();
                setAsked(true);
              })
            }
          >
            {asking.busy ? "Asking AI…" : "Ask AI"}
          </button>
        )}
      </Lines>
      {finding && (
        <div className="ai-answer" ref={answer} tabIndex={-1} role="group" aria-label={`AI answer about ${place}`}>
          <FindingText finding={finding} isTest={props.isTest} />
        </div>
      )}
      {unanswered && !finding && !isWaiting && !asking.problem && (
        <p className="quiet">No answer from AI: {unanswered}</p>
      )}
      {asking.problem && (
        <p className="notice error" role="alert">
          {asking.problem}
        </p>
      )}
      {(mayEdit || props.verdict) && (
        <div className="decisions" role="group" ref={choice} aria-label={`Whether this change affects ${place}`}>
          <span className="quiet">This change:</span>
          {(["needs_work", "not_affected"] as const).map((verdict) => (
            <Decide
              key={verdict}
              label={VERDICTS[verdict]}
              about={place}
              busy={reviewing.busy}
              pressed={props.verdict === verdict}
              onPress={() => decide(verdict)}
            />
          ))}
          {props.verdict && (
            <Decide label="Undo" about={place} busy={reviewing.busy} onPress={() => decide("withdrawn")} />
          )}
          {props.verdict && props.decidedBy && <span className="quiet">Decided by {visible(props.decidedBy)}</span>}
        </div>
      )}
      {reviewing.problem && (
        <p className="notice error" role="alert">
          Not saved: {reviewing.problem}
        </p>
      )}
      {props.children}
    </li>
  );
}

/** The closest lines of a piece, or all of them. */
function Lines(props: { item: Found; place: string; isShared: boolean; children: ReactNode }) {
  const { item, place, isShared } = props;
  const [whole, setWhole] = useState(false);
  const telling = new Set(item.lines.map((line) => line.number));
  const text = item.text
    .replace(/(\r\n|\r|\n)$/, "")
    .split(/\r\n|\r|\n/)
    .map((line, index) => ({ number: item.line_start + index, text: line }));
  // Without a shared word there is no closest line, so show how the piece starts.
  const lines = whole ? text : isShared ? item.lines : text.slice(0, FIRST_LINES);
  const isAll = !isShared && text.length <= FIRST_LINES;
  const label = whole ? "Show less" : `Show lines ${item.line_start} to ${item.line_end}`;
  return (
    <>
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
      <div className="decisions">
        {props.children}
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
      </div>
    </>
  );
}
