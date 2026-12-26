import { visible } from "@/lib/text";
import type { Finding } from "@/lib/types";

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

/** What the model said about one place. Only the quoted lines are facts. */
export function FindingText({ finding, isTest }: { finding: Finding; isTest: boolean }) {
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
