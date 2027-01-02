"use client";

import { useEffect, useRef, useState } from "react";

import { ApiError, askModel } from "@/lib/api";
import { count, money } from "@/lib/text";
import type { ChangeType, Judgement, Model } from "@/lib/types";
import { useAction } from "@/lib/use-action";

import { useMayEdit } from "../session";
import { Quoted } from "./quoted";
import { type Question, useAskAll } from "./use-ask-all";

const VERDICTS: Record<Judgement["verdict"], string> = {
  material: "AI thinks the meaning changed",
  non_material: "AI thinks the meaning is the same",
  uncertain: "AI cannot tell either",
};

const TYPES: Record<ChangeType, string> = {
  threshold_tightened: "stricter limit",
  threshold_relaxed: "looser limit",
  modality_strengthened: "stronger obligation",
  modality_weakened: "weaker obligation",
  scope_changed: "applies to something else",
  condition_changed: "different condition",
  exception_added: "exception added",
  exception_removed: "exception removed",
  behavior_added: "behavior added",
  behavior_removed: "behavior removed",
  clarification_only: "clearer wording only",
};

const isSimulated = (model: Model) => model.provider === "simulated";

export function AiSummary(props: {
  model: Model;
  sourceId: string;
  open: Question[]; // What has no answer yet.
  total: number;
  stopped: boolean;
  onAnswer: (place: number, answer: Judgement) => void;
  onLimit: () => void;
}) {
  const { model, open, total, stopped } = props;
  const { asking, problem, start, stop } = useAskAll(props);
  const mayEdit = useMayEdit();
  const status = useRef<HTMLParagraphElement>(null);
  const answered = total - open.length;

  const ask = async () => {
    await start(open);
    status.current?.focus(); // The button may be gone now, so the keyboard continues from here.
  };

  return (
    <div className="notice">
      <p>
        {isSimulated(model)
          ? "Test mode: “Ask AI” gives a made-up answer and sends nothing."
          : `“Ask AI” sends both texts of a change to OpenAI (${model.model}). This costs money${
              open.length > 1 ? `: for all ${open.length}, at most ${money(model.highest_cost_usd)}, usually far less` : ""
            }.`}
      </p>
      <p role="status" ref={status} tabIndex={-1}>
        AI has answered {answered} of {count(total, "change")} that the rules could not decide.
        {stopped && answered < total && " A limit is reached, so a person must check the rest."}
      </p>
      {mayEdit && asking && (
        <button type="button" onClick={stop}>
          Stop asking
        </button>
      )}
      {mayEdit && !asking && !stopped && open.length > 1 && (
        <button type="button" onClick={ask}>
          {answered === 0 ? `Ask AI about all ${total}` : `Ask AI about the other ${open.length}`}
        </button>
      )}
      {problem && <p role="alert">{problem}</p>}
    </div>
  );
}

export function AiAnswer(props: {
  model: Model;
  name: string;
  sourceId: string;
  question: Question;
  answer: Judgement | null;
  onAnswer: (place: number, answer: Judgement) => void;
  onLimit: () => void;
}) {
  const { model, answer, question } = props;
  const { busy, problem, run } = useAction();
  const [asked, setAsked] = useState(false);
  const mayEdit = useMayEdit();
  const result = useRef<HTMLDivElement>(null);

  // The button that had the focus is gone now, so move the focus to what replaced it.
  useEffect(() => {
    if (asked && answer) result.current?.focus();
  }, [asked, answer]);

  const ask = () =>
    run(async () => {
      try {
        props.onAnswer(question.old_place, await askModel(props.sourceId, question));
        setAsked(true);
      } catch (failure) {
        if (failure instanceof ApiError && failure.status === 429) props.onLimit();
        throw failure;
      }
    });

  if (!answer && !mayEdit) return null;
  if (!answer) {
    return (
      <div className="detail">
        <button type="button" aria-disabled={busy} aria-label={`Ask AI about ${props.name}`} onClick={ask}>
          {busy ? "Asking AI…" : "Ask AI"}
        </button>
        {problem && (
          <p className="notice error" role="alert">
            {problem}
          </p>
        )}
      </div>
    );
  }
  return (
    <div className="detail ai-answer" ref={result} tabIndex={-1} role="group" aria-label={`AI answer about ${props.name}`}>
      <p>
        <strong>{VERDICTS[answer.verdict]}</strong>
        {answer.verdict === "material" && `: ${answer.change_types.map((type) => TYPES[type]).join(", ")}`}
      </p>
      {answer.verdict === "material" && (
        <ul className="changes" aria-label="Words the AI points to">
          {(["old", "new"] as const).map((side) =>
            answer[side].map((quote) => (
              <li key={`${side} ${quote.char_start} ${quote.char_end}`}>
                <span className="change">{side === "old" ? "Earlier" : "Later"}</span>
                <span>
                  <Quoted quote={quote} side={side} marked />
                </span>
              </li>
            )),
          )}
        </ul>
      )}
      <p className="quiet">
        {isSimulated(model)
          ? "Made-up answer from test mode. No AI was used."
          : answer.verdict === "uncertain"
            ? "A person needs to decide."
            : "This is an opinion and can be wrong. Please check it."}
      </p>
    </div>
  );
}
