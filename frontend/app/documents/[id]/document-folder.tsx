"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";

import { moveSource } from "@/lib/api";
import { foldersOf } from "@/lib/folders";
import { visible } from "@/lib/text";
import type { SourceSummary } from "@/lib/types";
import { useAction } from "@/lib/use-action";
import { useApi } from "@/lib/use-api";

import { useMayEdit } from "../../session";

/** The folder of a document, and a form to change it. */
export function DocumentFolder(props: { id: string; folder: string | null; onMoved: () => void }) {
  const { folder } = props;
  const [draft, setDraft] = useState<string | null>(null); // Null while nothing is being changed.
  const { busy, problem, run } = useAction();
  const input = useRef<HTMLInputElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  const isOpen = draft !== null;
  const mayEdit = useMayEdit();
  const all = useApi<SourceSummary[]>(isOpen ? "/sources" : null);

  // The keyboard goes to the field, and back to the button afterwards.
  useEffect(() => {
    if (isOpen) input.current?.select();
    else if (wasOpen.current) button.current?.focus();
    wasOpen.current = isOpen;
  }, [isOpen]);

  if (!mayEdit && folder === null) return null;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (draft === null || !(await run(() => moveSource(props.id, draft.trim())))) return;
    setDraft(null);
    props.onMoved();
  }

  if (!isOpen) {
    return (
      <p className="title">
        <span>{folder === null ? "In no folder" : `Folder: ${visible(folder)}`}</span>
        {mayEdit && (
          <button type="button" className="small" ref={button} onClick={() => setDraft(folder ?? "")}>
            {folder === null ? "Put into a folder" : "Change folder"}
          </button>
        )}
      </p>
    );
  }
  return (
    <>
      <form
        className="one-field"
        onSubmit={save}
        onKeyDown={(event) => {
          if (event.key === "Escape" && !busy) setDraft(null);
        }}
      >
        <label>
          Folder (leave it empty for none)
          <input
            ref={input}
            value={draft}
            maxLength={100}
            autoComplete="off"
            list="folders"
            onChange={(event) => setDraft(event.target.value)}
          />
        </label>
        <datalist id="folders">
          {foldersOf(all.data ?? []).map(({ name }) => (
            <option key={name} value={name} />
          ))}
        </datalist>
        <button type="submit" className="primary" aria-disabled={busy}>
          {busy ? "Saving…" : "Save folder"}
        </button>
        <button type="button" aria-disabled={busy} onClick={() => !busy && setDraft(null)}>
          Cancel
        </button>
      </form>
      {problem && (
        <p className="notice error" role="alert">
          {problem}
        </p>
      )}
    </>
  );
}
