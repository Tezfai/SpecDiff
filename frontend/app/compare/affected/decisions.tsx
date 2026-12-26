import type { ReactNode } from "react";

import { formatDay, visible } from "@/lib/text";
import type { FileLink, Review } from "@/lib/types";

export const VERDICTS: Record<Review["verdict"], string> = {
  needs_work: "Needs work",
  not_affected: "Not affected",
};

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
          note={`Decided ${formatDay(link.decided_at)}. ${changeSince(link)}`}
        >
          {props.children(link)}
        </Decided>
      ))}
    </DecidedList>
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
            `Decided ${formatDay(item.decided_at)}. ${item.file_changed ? "The file changed since. Check again." : ""}`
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
