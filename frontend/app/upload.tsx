"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useId, useRef, useState } from "react";

import {
  ApiError,
  createSource,
  FILE_LIMITS,
  messageOf,
  type Recognized,
  recognize,
  type SourceSummary,
  type Suggestion,
  uploadVersion,
} from "@/lib/api";
import { count, formatDay, visible } from "@/lib/text";

const ACCEPTED = Object.keys(FILE_LIMITS).join(",");
const MAX_FILES = 20;
const SHOWN_SUGGESTIONS = 3;

/** What a file is: a new version of a stored document, or a new document. */
type Choice = { kind: "replace"; source: string } | { kind: "new" } | null;

type Item = {
  key: number;
  file: File;
  found?: Recognized;
  choice: Choice;
  name: string; // Used if it becomes a new document.
  isChosen: boolean; // Whether a person made the choice, so that it is never changed for them.
  notice?: string;
  error?: string;
  saved?: { name: string; address: string; isNew: boolean };
};

type Props = {
  documents: SourceSummary[];
  into?: SourceSummary; // On the page of one document, files are meant for that one.
  onSaved: () => void;
};

export function Upload({ documents, into, onSaved }: Props) {
  const router = useRouter();
  const [items, setItems] = useState<Item[]>([]);
  const [isOver, setIsOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const saving = useRef(false); // Changes at once, unlike `busy`, so two quick clicks save once.
  const nextKey = useRef(0);
  const picker = useRef<HTMLInputElement>(null);
  // Kept after a failed upload, so that trying again does not collide with its own document name.
  const created = useRef(new Map<string, string>());

  const patch = (key: number, changes: Partial<Item>) =>
    setItems((all) => all.map((item) => (item.key === key ? { ...item, ...changes } : item)));

  async function read(item: Item) {
    try {
      const found = await recognize(item.file);
      patch(item.key, {
        found,
        error: undefined,
        choice: suggest(found, into),
        name: visible(found.title ?? stem(item.file.name)).slice(0, 200),
      });
    } catch (failure) {
      patch(item.key, { error: messageOf(failure) });
    }
  }

  async function add(files: File[]) {
    if (busy || files.length === 0) return;
    setRefused(
      files.length > MAX_FILES
        ? `Choose at most ${MAX_FILES} files at once. The first ${MAX_FILES} are shown here.`
        : null,
    );
    const added = files
      .slice(0, MAX_FILES)
      .map((file): Item => ({ key: nextKey.current++, file, choice: null, name: "", isChosen: false }));
    setItems((all) => [...all.filter((item) => !item.saved), ...added]);
    for (const item of added) await read(item);
  }

  async function store(item: Item): Promise<{ source: string; version: string }> {
    if (item.choice?.kind === "replace") {
      const source = item.choice.source;
      return { source, version: await uploadVersion(source, item.file) };
    }
    const name = item.name.trim();
    const known = `${item.key} ${name}`;
    const source = created.current.get(known) ?? (await createSource(name)).id;
    created.current.set(known, source);
    return { source, version: await uploadVersion(source, item.file) };
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (saving.current) return;
    saving.current = true;
    const open = items.filter(isOpen);
    setBusy(true);
    const current = new Map(documents.map((item) => [item.id, item.current?.id]));
    let saved = 0;
    for (const item of open) {
      if (!item.choice) {
        patch(item.key, { error: "Choose what this file is first." });
        continue;
      }
      try {
        // A file saved a moment ago can be the document that this one replaces.
        if (saved > 0 && !item.isChosen) {
          const found = await recognize(item.file);
          const choice = suggest(found, into);
          if (!isSame(choice, item.choice)) {
            const notice = "This changed because of a file you just saved. Check it, then save again.";
            patch(item.key, { found, choice, notice, error: undefined });
            continue;
          }
        }
        const { source, version } = await store(item);
        const old = item.choice.kind === "replace" ? current.get(source) : undefined;
        current.set(source, version);
        saved += 1;
        const address = old
          ? `/compare?${new URLSearchParams({ source, old, new: version })}`
          : `/documents/${source}`;
        if (open.length === 1 && old) {
          router.push(address);
          return; // Stay busy, so that a second click cannot save it again.
        }
        const name =
          item.choice.kind === "new"
            ? item.name.trim()
            : (documents.find((other) => other.id === source)?.name ??
              item.found?.suggestions.find((other) => other.source_id === source)?.name ??
              "the document");
        patch(item.key, { saved: { name, address, isNew: !old }, error: undefined });
      } catch (failure) {
        const isTaken = failure instanceof ApiError && failure.status === 409;
        patch(item.key, {
          error: isTaken
            ? "A document with this name already exists. Choose another name."
            : messageOf(failure),
        });
      }
    }
    saving.current = false;
    setBusy(false);
    if (saved > 0) onSaved();
  }

  const open = items.filter(isOpen);
  const reading = items.some((item) => !item.found && !item.error);
  const only = items.length === 1 ? items[0] : undefined;
  return (
    <form className="upload" onSubmit={save}>
      <label
        className={isOver ? "drop over" : "drop"}
        onDragOver={(event) => {
          event.preventDefault();
          setIsOver(true);
        }}
        onDragLeave={() => setIsOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setIsOver(false);
          void add([...event.dataTransfer.files]);
        }}
      >
        <input
          ref={picker}
          type="file"
          multiple
          accept={ACCEPTED}
          className="hidden"
          aria-describedby="formats"
          onChange={(event) => {
            void add([...(event.target.files ?? [])]);
            event.target.value = ""; // So that the same file can be chosen again.
          }}
        />
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 16V4.5m0 0L7.5 9M12 4.5 16.5 9M4.5 15.5v3a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-3" />
        </svg>
        <span>
          <strong>{into ? "Upload a new version" : "Upload documents"}</strong>
          <span id="formats" className="quiet">
            Drop files here, or press to choose. Word (.docx) up to 10 MB, Markdown or plain text up to
            500 KB.
          </span>
        </span>
      </label>

      {refused && <p className="notice warning">{refused}</p>}
      {items.length > 0 && (
        <ul className="files">
          {items.map((item) => (
            <li key={item.key}>
              <FileItem
                item={item}
                documents={documents}
                into={into}
                onChange={(changes) => patch(item.key, changes)}
                onRetry={() => {
                  patch(item.key, { error: undefined });
                  void read(item);
                }}
              />
            </li>
          ))}
        </ul>
      )}

      {items.length > 0 && (
        <div className="actions">
          {open.length > 0 && (
            <button type="submit" className="primary" aria-disabled={busy || reading}>
              {busy ? "Saving…" : saveLabel(open, only)}
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              if (busy) return;
              setItems([]);
              setRefused(null);
              picker.current?.focus();
            }}
          >
            {open.length > 0 ? "Cancel" : "Done"}
          </button>
        </div>
      )}
    </form>
  );
}

function FileItem(props: {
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
  const copy =
    found?.copies.find((other) => other.is_current && (!into || other.source_id === into.id)) ??
    found?.copies[0];
  return (
    <>
      {heading}
      {!found && !item.error && <p role="status">Looking for the document it replaces…</p>}
      {item.notice && <p className="notice warning">{item.notice}</p>}
      {found && copy ? (
        <p role="status">
          This exact file is already stored as {copy.is_current ? "the current" : "an earlier"}{" "}
          version of <strong>{visible(copy.name)}</strong>
          {copy.is_current
            ? ", so there is nothing to save. "
            : ". SpecDiff cannot make an earlier version the current one again yet. "}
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

function Choices(props: {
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

function isOpen(item: Item): boolean {
  return !item.saved && item.found !== undefined && item.found.copies.length === 0;
}

function suggest(found: Recognized, into?: SourceSummary): Choice {
  if (into) {
    const fits = found.suggestions.some((other) => other.source_id === into.id);
    return fits && !betterThan(into, found) ? { kind: "replace", source: into.id } : null;
  }
  const first = found.suggestions[0];
  if (found.decision === "match" && first) return { kind: "replace", source: first.source_id };
  return found.decision === "new" ? { kind: "new" } : null;
}

/** The document that this file replaces, if that is clearly not the one it was uploaded to. */
function betterThan(into: SourceSummary, found: Recognized): Suggestion | undefined {
  const first = found.suggestions[0];
  return found.decision === "match" && first?.source_id !== into.id ? first : undefined;
}

function isSame(first: Choice, second: Choice): boolean {
  return first?.kind === "replace" && second?.kind === "replace"
    ? first.source === second.source
    : first?.kind === second?.kind;
}

function explain(found: Recognized, into?: SourceSummary): string {
  const first = found.suggestions[0];
  if (into) {
    const better = betterThan(into, found);
    if (better) return `This looks like a new version of “${visible(better.name)}” instead. What is it?`;
    return found.suggestions.some((other) => other.source_id === into.id)
      ? "Save this file as"
      : `This file has little in common with “${visible(into.name)}”. What is it?`;
  }
  if (!first) return "No stored document looks like this one, so it seems to be new.";
  return found.decision === "match"
    ? `This looks like a new version of “${visible(first.name)}”.`
    : "This is similar to a stored document, but SpecDiff is not sure. What is it?";
}

function evidence(other: Suggestion): string {
  const name = other.same_name ? "The names match." : "The names differ.";
  const file = `Current version: ${visible(other.filename ?? "unnamed file")}, ${formatDay(other.created_at)}.`;
  return `${other.shared} of ${count(other.total, "passage")} are the same or nearly the same. ${name} ${file}`;
}

function saveLabel(open: Item[], only?: Item): string {
  if (open.length > 1) return `Save ${open.length} files`;
  return (only ?? open[0])?.choice?.kind === "new" ? "Save document" : "Save and show changes";
}

function stem(filename: string): string {
  return filename.replace(/\.[^.]*$/, "") || filename;
}
