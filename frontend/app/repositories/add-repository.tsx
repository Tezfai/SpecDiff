"use client";

import { useRef, useState } from "react";

import { followRepository } from "@/lib/api";
import { useAction } from "@/lib/use-action";

export function AddRepository({ canAddPrivate, onAdded }: { canAddPrivate: boolean; onAdded: () => void }) {
  const [name, setName] = useState("");
  const field = useRef<HTMLInputElement>(null);
  const { busy, problem, run } = useAction();

  async function add(event: React.FormEvent) {
    event.preventDefault();
    const isAdded = await run(async () => {
      await followRepository(name);
      setName("");
      onAdded();
    });
    field.current?.focus();
    if (!isAdded) field.current?.select(); // So that the wrong name can be typed over.
  }

  return (
    <>
      <form className="one-field" onSubmit={(event) => void add(event)}>
        <label>
          {canAddPrivate ? "Repository on GitHub" : "Public repository on GitHub"}
          <input
            ref={field}
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="owner/name"
            maxLength={300}
            pattern=".*\S.*"
            required
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            aria-describedby="repository-help"
          />
        </label>
        <button type="submit" className="primary" aria-disabled={busy}>
          {busy ? "Asking GitHub…" : "Add repository"}
        </button>
      </form>
      <p id="repository-help" className="quiet">
        Its address works too. SpecDiff only reads it.
        {canAddPrivate &&
          " If you add a private one, everyone who is invited here can see its code."}
      </p>
      {problem && (
        <p className="notice error" role="alert">
          {problem}
        </p>
      )}
    </>
  );
}
