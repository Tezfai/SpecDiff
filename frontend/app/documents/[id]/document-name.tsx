"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";

import { renameSource } from "@/lib/api";
import { visible } from "@/lib/text";
import { useAction } from "@/lib/use-action";

import { useMayEdit } from "../../session";

/** The name of a document as its heading, and a form to change it. */
export function DocumentName(props: { id: string; name: string; onRenamed: () => void }) {
  const [draft, setDraft] = useState<string | null>(null); // Null while nothing is being changed.
  const { busy, problem, run } = useAction();
  const input = useRef<HTMLInputElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  const isOpen = draft !== null;
  const mayEdit = useMayEdit();

  // The keyboard goes to the name, and back to the button afterwards.
  useEffect(() => {
    if (isOpen) input.current?.select();
    else if (wasOpen.current) button.current?.focus();
    wasOpen.current = isOpen;
  }, [isOpen]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (draft === null) return;
    const isSaved = await run(() => renameSource(props.id, draft.trim()));
    if (!isSaved) return;
    setDraft(null);
    props.onRenamed();
  }

  return (
    <>
      <div className="title">
        <h1>{visible(props.name)}</h1>
        {!isOpen && mayEdit && (
          <button type="button" className="small" ref={button} onClick={() => setDraft(props.name)}>
            Rename
          </button>
        )}
      </div>
      {isOpen && (
        <form
          className="one-field"
          onSubmit={save}
          onKeyDown={(event) => {
            if (event.key === "Escape" && !busy) setDraft(null);
          }}
        >
          <label>
            New name
            <input
              ref={input}
              value={draft}
              required
              maxLength={200}
              pattern=".*\S.*"
              autoComplete="off"
              onChange={(event) => setDraft(event.target.value)}
            />
          </label>
          <button type="submit" className="primary" aria-disabled={busy}>
            {busy ? "Saving…" : "Save name"}
          </button>
          <button type="button" aria-disabled={busy} onClick={() => !busy && setDraft(null)}>
            Cancel
          </button>
        </form>
      )}
      {isOpen && problem && (
        <p className="notice error" role="alert">
          {problem}
        </p>
      )}
    </>
  );
}
