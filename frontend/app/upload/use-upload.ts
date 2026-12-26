"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { ApiError, createSource, messageOf, recognize, uploadVersion } from "@/lib/api";
import { visible } from "@/lib/text";
import type { Recognized, SourceSummary } from "@/lib/types";

import { type Choice, currentCopy, isSame, suggest } from "./suggest";

const MAX_FILES = 20;

/** One chosen file, until it is saved. */
export type Item = {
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

/** Whether this file can still be saved. */
export function isOpen(item: Item): boolean {
  return !item.saved && item.found !== undefined && !currentCopy(item.found);
}

/** The chosen files: reads each one, suggests what it is, and saves them one after another. */
export function useUpload(props: { documents: SourceSummary[]; into?: SourceSummary; onSaved: () => void }) {
  const { documents, into, onSaved } = props;
  const router = useRouter();
  const [items, setItems] = useState<Item[]>([]);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const saving = useRef(false); // Changes at once, unlike `busy`, so two quick clicks save once.
  const nextKey = useRef(0);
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

  async function save() {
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
        if (saved > 0) {
          const found = await recognize(item.file);
          const choice = suggest(found, into);
          if (currentCopy(found)) {
            patch(item.key, { found, error: undefined });
            continue;
          }
          if (!item.isChosen && !isSame(choice, item.choice)) {
            const notice = "This changed because of a file you just saved. Check it, then save again.";
            patch(item.key, { found, choice, notice, error: undefined });
            continue;
          }
        }
        const { source, version } = await store(item);
        const old = item.choice.kind === "replace" ? current.get(source) : undefined;
        current.set(source, version);
        saved += 1;
        const address =
          old && old !== version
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

  function clear() {
    if (busy) return;
    setItems([]);
    setRefused(null);
  }

  function retry(item: Item) {
    patch(item.key, { error: undefined });
    void read(item);
  }

  return { items, busy, refused, add, patch, retry, save, clear };
}

function stem(filename: string): string {
  return filename.replace(/\.[^.]*$/, "") || filename;
}
