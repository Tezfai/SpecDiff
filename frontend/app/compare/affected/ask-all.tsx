"use client";

import { useRef } from "react";

import { count, money } from "@/lib/text";
import type { Checks, Finding, ModelInUse } from "@/lib/types";
import { useAction } from "@/lib/use-action";

const SAID: [Finding["impact"], string][] = [
  ["likely", "needs work"],
  ["possible", "may need work"],
  ["none", "not affected"],
  ["uncertain", "cannot tell"],
];

/** Ask the AI about every place with one button. The server goes on when this page is closed. */
export function AskAll(props: {
  checks: Checks;
  pieces: string[];
  checker: ModelInUse;
  unreachable: string | null;
  onSend: (action: "start" | "stop") => Promise<void>;
}) {
  const { checks, pieces, checker, unreachable, onSend } = props;
  const { busy, problem, run } = useAction();
  const status = useRef<HTMLParagraphElement>(null);
  const answers = pieces.flatMap((piece) => checks.findings[piece] ?? []);
  const waiting = pieces.filter((piece) => checks.waiting.includes(piece)).length;
  const failed = pieces.filter((piece) => checks.problems[piece]).length;
  const open = pieces.length - answers.length - waiting;
  const opinions = SAID.map(([impact, text]) => ({
    text,
    number: answers.filter((answer) => answer.impact === impact).length,
  })).filter((item) => item.number > 0);

  const press = async (action: "start" | "stop") => {
    // The pressed button disappears, so the keyboard continues from the status.
    if (await run(() => onSend(action))) status.current?.focus();
  };

  return (
    <div className="ask-all" role="group" aria-label="Ask AI about all places">
      <p role="status" ref={status} tabIndex={-1}>
        {answers.length + waiting + failed === 0 ? (
          "AI has not looked at these places yet."
        ) : (
          <>
            <strong>
              AI has answered {answers.length} of {pieces.length}
            </strong>
            {opinions.length > 0 && `: ${opinions.map((item) => `${item.number} ${item.text}`).join(", ")}`}.{" "}
          </>
        )}
        {waiting > 0 && `${waiting} still to come. You can leave this page. `}
        {waiting === 0 && failed > 0 && `${count(failed, "place")} got no answer. The reason is at each place.`}
      </p>
      {waiting > 0 && (unreachable ?? checks.note) && <p className="quiet">{unreachable ?? checks.note}</p>}
      {waiting > 0 ? (
        <button type="button" aria-disabled={busy} onClick={() => press("stop")}>
          Stop asking
        </button>
      ) : (
        open > 0 &&
        checks.left > 0 && (
          <>
            <button type="button" aria-disabled={busy} onClick={() => press("start")}>
              {open === pieces.length ? `Ask AI about all ${pieces.length}` : `Ask AI about the other ${open}`}
            </button>
            <p className="quiet">
              {checker.is_local
                ? "Test mode: the answers are made up, and nothing is sent."
                : `This sends each of these places to ${checker.provider}. It costs at most ${money(checks.highest_cost_usd)}, usually far less.`}
              {checks.may_stop_early && " If that is not enough, each place without an answer says so."}
              {checks.left < open && ` Only ${checks.left} more can be asked about in this comparison.`}
            </p>
          </>
        )
      )}
      {waiting === 0 && open > 0 && checks.left === 0 && (
        <p className="quiet">
          The limit of AI questions about files is reached for this comparison, so check the rest yourself.
        </p>
      )}
      {problem && (
        <p className="notice error" role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}
