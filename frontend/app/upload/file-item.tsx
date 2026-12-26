import Link from "next/link";

import { count, visible } from "@/lib/text";
import type { SourceSummary } from "@/lib/types";

import { Choices } from "./choices";
import { currentCopy } from "./suggest";
import type { Item } from "./use-upload";

/** One chosen file: what it seems to be, the choices, and what became of it. */
export function FileItem(props: {
  item: Item;
  documents: SourceSummary[];
  into?: SourceSummary;
  onChange: (changes: Partial<Item>) => void;
  onRetry: () => void;
}) {
  const { item, into } = props;
  const { found, saved } = item;
  const heading = (
    <p className="file-name">
      {visible(item.file.name)}
      {found && (
        <span className="quiet">
          {count(found.passage_count, "passage")}, {count(found.requirement_count, "requirement")}
        </span>
      )}
    </p>
  );
  if (saved) {
    return (
      <>
        {heading}
        <p role="status">
          {saved.isNew ? "Saved as " : "Saved as a new version of "}
          <strong>{visible(saved.name)}</strong>.{" "}
          <Link href={saved.address}>{saved.isNew ? "Open document" : "See changes"}</Link>
        </p>
      </>
    );
  }
  const copy = found && currentCopy(found, into);
  return (
    <>
      {heading}
      {!found && !item.error && <p role="status">Looking for the document it replaces…</p>}
      {item.notice && <p className="notice warning">{item.notice}</p>}
      {found && copy ? (
        <p role="status">
          This exact file is already the current version of <strong>{visible(copy.name)}</strong>, so there is
          nothing to save.{" "}
          <Link href={`/documents/${copy.source_id}`}>Open document</Link>
        </p>
      ) : (
        found && <Choices {...props} found={found} />
      )}
      {found && found.unreadable.length > 0 && (
        <p className="notice warning">
          Not checked, because the stored file cannot be read: {found.unreadable.map(visible).join(", ")}
        </p>
      )}
      {item.error && (
        <div className="notice error" role="alert">
          <p>{item.error}</p>
          {!found && (
            <button type="button" onClick={props.onRetry}>
              Try again
            </button>
          )}
        </div>
      )}
    </>
  );
}
