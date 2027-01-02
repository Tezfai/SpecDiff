"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useRef, useState } from "react";

import { removeSource } from "@/lib/api";
import { count, visible } from "@/lib/text";
import { useAction } from "@/lib/use-action";

import { useMe } from "../../session";

/** Remove the document with all versions. Only an admin can, after typing its name. */
export function DocumentRemoval(props: { id: string; name: string; versions: number }) {
  const router = useRouter();
  const [typed, setTyped] = useState<string | null>(null); // Null while nobody wants to remove it.
  const { busy, problem, run } = useAction();
  const input = useRef<HTMLInputElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  const isOpen = typed !== null;
  const isAdmin = useMe()?.role === "admin";

  // The keyboard goes to the field, and back to the button after "Cancel".
  useEffect(() => {
    if (isOpen) input.current?.focus();
    else if (wasOpen.current) button.current?.focus();
    wasOpen.current = isOpen;
  }, [isOpen]);

  if (!isAdmin) return null;

  async function remove(event: FormEvent) {
    event.preventDefault();
    if (typed !== null && (await run(() => removeSource(props.id, typed.trim())))) router.replace("/");
  }

  return (
    <section aria-labelledby="removal" className="block removal">
      <h2 id="removal">Remove this document</h2>
      <p>
        This deletes {props.versions > 0 ? `${count(props.versions, "version")}, the original files, and ` : ""}
        all links, decisions and AI answers about it. It cannot be undone. Issues on GitHub stay there.
      </p>
      {!isOpen ? (
        <button type="button" className="danger" ref={button} onClick={() => setTyped("")}>
          Remove document
        </button>
      ) : (
        <form
          className="one-field"
          onSubmit={remove}
          onKeyDown={(event) => {
            if (event.key === "Escape" && !busy) setTyped(null);
          }}
        >
          <label>
            <span>
              Type <strong>{visible(props.name)}</strong> to confirm
            </span>
            <input
              ref={input}
              value={typed}
              required
              maxLength={200}
              autoComplete="off"
              spellCheck={false}
              onChange={(event) => setTyped(event.target.value)}
            />
          </label>
          <button type="submit" className="danger" aria-disabled={busy}>
            {busy ? "Removing…" : "Remove for good"}
          </button>
          <button type="button" aria-disabled={busy} onClick={() => !busy && setTyped(null)}>
            Cancel
          </button>
        </form>
      )}
      {isOpen && problem && (
        <p className="notice error" role="alert">
          {problem}
        </p>
      )}
    </section>
  );
}
