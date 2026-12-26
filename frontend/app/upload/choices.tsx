import { useId } from "react";

import { visible } from "@/lib/text";
import type { Recognized, SourceSummary } from "@/lib/types";

import { betterThan, type Choice, evidence, explain } from "./suggest";
import type { Item } from "./use-upload";

const SHOWN_SUGGESTIONS = 3;

/** Asks what a file is, with the suggested answer chosen. */
export function Choices(props: {
  item: Item;
  found: Recognized;
  documents: SourceSummary[];
  into?: SourceSummary;
  onChange: (changes: Partial<Item>) => void;
}) {
  const { item, found, into } = props;
  const id = useId();
  const better = into && betterThan(into, found);
  const suggestions = into
    ? found.suggestions.filter((other) => other.source_id === into.id || other === better)
    : found.suggestions.slice(0, SHOWN_SUGGESTIONS);
  const others = props.documents.filter(
    (document) => !suggestions.some((other) => other.source_id === document.id),
  );
  const firstOther = others[0];
  const chosen = item.choice?.kind === "replace" ? item.choice.source : null;
  const isOther = chosen !== null && others.some((document) => document.id === chosen);
  const choose = (choice: Choice) =>
    props.onChange({ choice, isChosen: true, notice: undefined, error: undefined });

  if (props.documents.length === 0) {
    return (
      <label>
        Save as a new document with this name
        <NameInput item={item} onChange={props.onChange} />
      </label>
    );
  }
  return (
    <fieldset className="choices">
      <legend>
        <span role="status">{explain(found, into)}</span>
      </legend>
      {suggestions.map((other) => (
        <label key={other.source_id} className="choice">
          <input
            type="radio"
            name={id}
            checked={chosen === other.source_id}
            onChange={() => choose({ kind: "replace", source: other.source_id })}
          />
          <span>
            A new version of <strong>{visible(other.name)}</strong>
            <span className="quiet">{evidence(other)}</span>
          </span>
        </label>
      ))}
      {firstOther && (
        <div className="choice">
          <input
            type="radio"
            name={id}
            id={`${id}-other`}
            checked={isOther}
            onChange={() => choose({ kind: "replace", source: firstOther.id })}
          />
          <span>
            <label htmlFor={`${id}-other`}>
              A new version of{" "}
              {into ? (
                <strong>{visible(into.name)}</strong>
              ) : suggestions.length > 0 ? (
                "another document"
              ) : (
                "a stored document"
              )}
            </label>
            {isOther && !into && (
              <select
                aria-label="Document that this file replaces"
                value={chosen ?? ""}
                onChange={(event) => choose({ kind: "replace", source: event.target.value })}
              >
                {others.map((document) => (
                  <option key={document.id} value={document.id}>
                    {visible(document.name)}
                  </option>
                ))}
              </select>
            )}
          </span>
        </div>
      )}
      <div className="choice">
        <input
          type="radio"
          name={id}
          id={`${id}-new`}
          checked={item.choice?.kind === "new"}
          onChange={() => choose({ kind: "new" })}
        />
        <span>
          <label htmlFor={`${id}-new`}>A new document</label>
          {item.choice?.kind === "new" && <NameInput item={item} onChange={props.onChange} />}
        </span>
      </div>
    </fieldset>
  );
}

function NameInput(props: { item: Item; onChange: (changes: Partial<Item>) => void }) {
  return (
    <input
      aria-label="Name of the new document"
      value={props.item.name}
      required
      maxLength={200}
      pattern=".*\S.*"
      autoComplete="off"
      onChange={(event) => props.onChange({ name: event.target.value, error: undefined })}
    />
  );
}
