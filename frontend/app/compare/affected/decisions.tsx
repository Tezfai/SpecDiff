import type { ReactNode } from "react";

import { formatDay, visible } from "@/lib/text";
import type { FileLink, Kind, Review } from "@/lib/types";

import { useMayEdit } from "../../session";

export const VERDICTS: Record<Review["verdict"], string> = {
  needs_work: "Needs work",
  not_affected: "Not affected",
};

const KINDS: Record<Kind, { button: string; said: string }> = {
  implements: { button: "Builds it", said: "builds this requirement" },
  tests: { button: "Tests it", said: "tests this requirement" },
  documents: { button: "Describes it", said: "describes this requirement" },
  configures: { button: "Sets its values", said: "sets values for this requirement" },
};

/** What a person said that a file does, to follow the name of the file. */
export const doing = (kind: Kind) => KINDS[kind].said;

/** When, and by whom if people sign in. */
const decision = (item: FileLink | Review) =>
  `Decided ${formatDay(item.decided_at)}${item.decided_by ? ` by ${visible(item.decided_by)}` : ""}`;

/** Whether nothing changed since the decision, so that it can be relied on. */
export const holds = (link: FileLink) => !link.requirement_changed && !link.file_changed && !link.file_missing;

export function changeSince(link: FileLink): string {
  if (link.file_missing) return "The file is no longer in the newest commit that was added.";
  if (link.requirement_changed && link.file_changed) return "The requirement and the file changed since. Check again.";
  if (link.requirement_changed) return "The requirement changed since. Check again.";
  return link.file_changed ? "The file changed since. Check again." : "";
}

/** A small button that names what it is about for people who cannot see where it stands. */
export function Decide(props: { label: string; about: string; busy: boolean; pressed?: boolean; onPress: () => void }) {
  // Someone who may only look sees what was decided, but no button.
  if (!useMayEdit()) return props.pressed ? <strong>{props.label}</strong> : null;
  return (
    <button
      type="button"
      className="small"
      aria-label={`${props.label}: ${props.about}`}
      aria-disabled={props.busy}
      aria-pressed={props.pressed}
      onClick={props.onPress}
    >
      {props.label}
    </button>
  );
}

/** Files that a person decided about, with buttons for each. */
export function FileList(props: { title?: string; files: FileLink[]; children: (link: FileLink) => ReactNode }) {
  return (
    <DecidedList title={props.title}>
      {props.files.map((link) => (
        <Decided
          key={link.path}
          path={link.path}
          note={`${link.kind ? `${doing(link.kind)}. ` : ""}${decision(link)}. ${changeSince(link)}`}
        >
          {props.children(link)}
        </Decided>
      ))}
    </DecidedList>
  );
}

/** Say what a linked file does. The guess from its name is only a hint until a person presses it. */
export function KindChoice(props: { link: FileLink; busy: boolean; onChoose: (kind: Kind) => void }) {
  const { link, busy, onChoose } = props;
  const mayEdit = useMayEdit();
  if (!mayEdit) return null; // What was said already is in the text above.
  const about = visible(link.path);
  const guess = link.kind === null ? link.suggested_kind : null;
  return (
    <div className="decisions kinds" role="group" aria-label={`What ${about} does for this requirement`}>
      <span className="quiet">This file:</span>
      {(Object.keys(KINDS) as Kind[]).map((kind) => (
        <Decide
          key={kind}
          label={KINDS[kind].button}
          about={about}
          busy={busy}
          pressed={link.kind === kind}
          onPress={() => link.kind !== kind && onChoose(kind)}
        />
      ))}
      {guess && <span className="quiet">Its name suggests “{KINDS[guess].button}”.</span>}
    </div>
  );
}

/** Decisions about places that this search did not show again. */
export function EarlierReviews(props: { reviews: Review[]; busy: boolean; onRemove: (review: Review) => void }) {
  return (
    <DecidedList title="Decided before">
      {props.reviews.map((item) => (
        <Decided
          key={item.chunk_id}
          path={item.path}
          note={
            `Lines ${item.line_start} to ${item.line_end}: ${VERDICTS[item.verdict].toLowerCase()}. ` +
            `${decision(item)}. ${item.file_changed ? "The file changed since. Check again." : ""}`
          }
        >
          <Decide
            label="Remove decision"
            about={`${visible(item.path)}, lines ${item.line_start} to ${item.line_end}`}
            busy={props.busy}
            onPress={() => props.onRemove(item)}
          />
        </Decided>
      ))}
    </DecidedList>
  );
}

function DecidedList({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <div className="linked">
      {title && <h3>{title}</h3>}
      <ul>{children}</ul>
    </div>
  );
}

function Decided({ path, note, children }: { path: string; note: string; children: ReactNode }) {
  return (
    <li>
      <p>
        <span className="path">{visible(path)}</span> <span className="quiet">{note}</span>
      </p>
      <div className="decisions">{children}</div>
    </li>
  );
}
