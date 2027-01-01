"use client";

import { useContext, useId, useState } from "react";

import { groupOf } from "@/lib/outcomes";
import { visible } from "@/lib/text";
import type {
  Assessment,
  Comparison,
  Difference,
  Judgement,
  ModelInUse,
  Outcome,
  Part,
  Passage,
  Repository,
  Row,
} from "@/lib/types";

import { AffectedCode, mayAffect } from "./affected/affected-code";
import { AiAnswer } from "./ai";
import { Evidence } from "./evidence";
import { Formats, nameOf, Quoted } from "./quoted";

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
  version: ["Version number", "About the document itself"],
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

export function RowItem(props: {
  row: Row;
  comparison: Comparison;
  oldName: string;
  newName: string;
  sourceId: string;
  repository: Repository | null;
  checker: ModelInUse | null;
  isMoved: boolean;
  answer: Judgement | null;
  onAnswer: (place: number, answer: Judgement) => void;
  onLimit: () => void;
}) {
  const { row, comparison } = props;
  const [open, setOpen] = useState(false);
  const id = useId();
  const [first, second] = [row.old[0], row.new[0]];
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
      {comparison.model && row.can_ask && first && second && (
        <AiAnswer
          model={comparison.model}
          name={name}
          sourceId={props.sourceId}
          question={{
            old: comparison.old.id,
            new: comparison.new.id,
            old_place: first.place,
            new_place: second.place,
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
        {open && (
          <Evidence
            row={row}
            versions={{
              old: { id: comparison.old.id, name: props.oldName },
              new: { id: comparison.new.id, name: props.newName },
            }}
          />
        )}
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
    case "item":
      return `Part of a list ${step}`;
    case "term":
      return "Other word";
    default:
      return `${kind.charAt(0).toUpperCase()}${kind.slice(1)} ${step}`;
  }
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
          {passage.label && passage.kind !== "heading" && (
            <h3>
              {visible(passage.label)}
              {passage.title && <span> {visible(passage.title)}</span>}
            </h3>
          )}
          {!passage.label && passage.title && <h3>{visible(passage.title)}</h3>}
          <p className="text">
            {passage.kind === "heading" && passage.label && `${visible(passage.label)} `}
            {props.parts
              ? props.parts.map((part, index) =>
                  part.changed ? (
                    <Trimmed key={index} text={visible(part.text)} as={Changed} />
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

/** Mark the words and not the space around them, which looks like a stain at the end of a line. */
function Trimmed({ text, as: Mark }: { text: string; as: "del" | "ins" }) {
  const words = text.trim();
  if (!words) return <Mark>{text}</Mark>; // Only the space differs, so that is what to mark.
  const start = text.indexOf(words);
  return (
    <>
      {text.slice(0, start)}
      <Mark>{words}</Mark>
      {text.slice(start + words.length)}
    </>
  );
}
