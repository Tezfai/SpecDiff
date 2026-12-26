"use client";

import { useEffect, useRef, useState } from "react";

import { ApiError, askModel, type ChangeType, type Judgement, messageOf, type Model } from "@/lib/api";
import { count } from "@/lib/text";

import { Quoted } from "./quoted";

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

export function AiSummary(props: { model: Model; answered: number; total: number; stopped: boolean }) {
  const { model, answered, total, stopped } = props;
  return (
    <div className="notice">
      <p>
        {isSimulated(model)
          ? "Test mode: “Ask AI” gives a made-up answer and sends nothing."
          : `“Ask AI” sends both texts of that one change to OpenAI (${model.model}). This costs money.`}
      </p>
      <p role="status">
        AI has answered {answered} of {count(total, "change")} that the rules could not decide.
        {stopped && answered < total && " A limit is reached, so a person must check the rest."}
      </p>
    </div>
  );
}

export function AiAnswer(props: {
  model: Model;
  name: string;
  sourceId: string;
  question: Parameters<typeof askModel>[1];
  answer: Judgement | null;
  onAnswer: (position: number, answer: Judgement) => void;
  onLimit: () => void;
}) {
  const { model, answer, question } = props;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [asked, setAsked] = useState(false);
  const result = useRef<HTMLDivElement>(null);

  // The button that had the focus is gone now, so move the focus to what replaced it.
  useEffect(() => {
    if (asked && answer) result.current?.focus();
  }, [asked, answer]);

  async function ask() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      props.onAnswer(question.old_position, await askModel(props.sourceId, question));
      setAsked(true);
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 429) props.onLimit();
      setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  }

  if (!answer) {
    return (
      <div className="detail">
        <button type="button" aria-disabled={busy} aria-label={`Ask AI about ${props.name}`} onClick={ask}>
          {busy ? "Asking AI…" : "Ask AI"}
        </button>
        {error && (
          <p className="notice error" role="alert">
            {error}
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
