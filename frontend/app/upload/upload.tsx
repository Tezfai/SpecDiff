"use client";

import { useRef, useState } from "react";

import { FILE_LIMITS } from "@/lib/api";
import type { SourceSummary } from "@/lib/types";

import { FileItem } from "./file-item";
import { isOpen, type Item, useUpload } from "./use-upload";

const ACCEPTED = Object.keys(FILE_LIMITS).join(",");

type Props = {
  documents: SourceSummary[];
  into?: SourceSummary; // On the page of one document, files are meant for that one.
  onSaved: () => void;
};

export function Upload({ documents, into, onSaved }: Props) {
  const { items, busy, refused, add, patch, retry, save, clear } = useUpload({ documents, into, onSaved });
  const [isOver, setIsOver] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const open = items.filter(isOpen);
  const reading = items.some((item) => !item.found && !item.error);
  const only = items.length === 1 ? items[0] : undefined;
  return (
    <form className="upload" onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}>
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
            Drop files here, or press to choose. Word (.docx) or PDF up to 10 MB, Markdown or plain
            text up to 500 KB.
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
                onRetry={() => retry(item)}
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
              clear();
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

function saveLabel(open: Item[], only?: Item): string {
  if (open.length > 1) return `Save ${open.length} files`;
  return (only ?? open[0])?.choice?.kind === "new" ? "Save document" : "Save and show changes";
}
