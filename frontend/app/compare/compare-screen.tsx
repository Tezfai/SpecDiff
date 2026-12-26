"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  type ComparedVersion,
  type Comparison,
  type Issue,
  type Source,
  type Version,
} from "@/lib/api";
import { count, formatDate, placeName, visible } from "@/lib/text";
import { useApi } from "@/lib/use-api";

import { Failure } from "../failure";
import { Formats } from "./quoted";
import { Rows } from "./rows";

const ISSUES: Record<Issue["kind"], string> = {
  duplicate_label: "This label was already used earlier in the document.",
  empty_requirement: "This label has no requirement text.",
  skipped_text: "This looks like a requirement, but is compared as ordinary text.",
  tracked_changes:
    "Tracked changes are waiting here. They are compared as if accepted. Accept or reject them in Word to be sure.",
  hidden_text: "Text that Word hides is left out.",
  struck_text: "Text that is struck out is compared like any other text.",
  unread_content: "A picture, chart, formula, symbol or embedded file here is not compared.",
};
// These can make the document mean something else than what is compared, so they are open at first.
const SERIOUS = new Set<Issue["kind"]>(["tracked_changes", "hidden_text", "struck_text"]);
const SHOWN_PLACES = 20;

function versionName(version: { filename: string | null }): string {
  return visible(version.filename ?? "Unnamed file");
}

export function CompareScreen() {
  const router = useRouter();
  const search = useSearchParams();
  const sourceId = search.get("source");
  const source = useApi<Source>(sourceId && `/sources/${encodeURIComponent(sourceId)}`);

  const versions = source.data?.versions ?? [];
  const oldId = search.get("old") ?? versions.at(-2)?.id ?? null;
  const newId = search.get("new") ?? versions.at(-1)?.id ?? null;
  const ready = source.data && oldId && newId && oldId !== newId;
  const comparison = useApi<Comparison>(
    ready
      ? `/sources/${source.data?.id}/comparison?${new URLSearchParams({ old: oldId, new: newId })}`
      : null,
  );

  function show(changes: Record<string, string>) {
    const next = new URLSearchParams(search);
    if (oldId) next.set("old", oldId);
    if (newId) next.set("new", newId);
    for (const [key, value] of Object.entries(changes)) next.set(key, value);
    router.replace(`/compare?${next}`, { scroll: false });
  }

  if (!sourceId) {
    return (
      <div className="page">
        <h1>No document chosen</h1>
        <p>
          <Link href="/">Choose or upload a document</Link>
        </p>
      </div>
    );
  }
  if (source.error) {
    return (
      <div className="page">
        <h1>Document not available</h1>
        <Failure message={source.error} retry={source.reload} />
        <p>
          <Link href="/">Back to all documents</Link>
        </p>
      </div>
    );
  }
  if (!source.data) {
    return (
      <div className="page">
        <p role="status">Loading document…</p>
      </div>
    );
  }

  return (
    <div className="page wide">
      <header className="head">
        <nav aria-label="Breadcrumb" className="crumbs">
          <Link href="/">Documents</Link>
          <span aria-hidden="true">/</span>
          <Link href={`/documents/${source.data.id}`}>History</Link>
        </nav>
        <h1>{visible(source.data.name)}</h1>
      </header>
      <div className="toolbar">
        {versions.length > 1 && (
          <>
            <VersionSelect
              label="Earlier version"
              versions={versions}
              value={oldId}
              onChange={(id) => show({ old: id })}
            />
            <VersionSelect
              label="Later version"
              versions={versions}
              value={newId}
              onChange={(id) => show({ new: id })}
            />
          </>
        )}
        <Link href={`/documents/${source.data.id}`} className="button">
          Upload a new version
        </Link>
      </div>

      {versions.length < 2 ? (
        <p className="notice">
          {versions.length === 0
            ? "This document has no versions yet. Upload two versions to compare them."
            : "This document has one version. Upload another to compare them."}
        </p>
      ) : oldId === newId ? (
        <p className="notice">Choose two different versions.</p>
      ) : comparison.error ? (
        <Failure message={comparison.error} retry={comparison.reload} />
      ) : !comparison.data ? (
        <p role="status">Comparing versions…</p>
      ) : (
        <>
          {!comparison.data.complete && (
            <p className="notice warning">
              Some passages here are too alike to check every possible match. Matches may be missing or
              wrong.
            </p>
          )}
          <Warnings version={comparison.data.old} />
          <Warnings version={comparison.data.new} />
          <Formats value={{ old: comparison.data.old.source_format, new: comparison.data.new.source_format }}>
            <Rows
              key={`${oldId} ${newId}`}
              sourceId={source.data.id}
              comparison={comparison.data}
              oldName={versionName(comparison.data.old)}
              newName={versionName(comparison.data.new)}
              filter={search.get("show")}
              onFilter={(filter) => show({ show: filter })}
            />
          </Formats>
        </>
      )}
    </div>
  );
}

function VersionSelect(props: {
  label: string;
  versions: Version[];
  value: string | null;
  onChange: (id: string) => void;
}) {
  const known = props.versions.some((version) => version.id === props.value);
  return (
    <label>
      {props.label}
      <select
        value={known ? (props.value ?? "") : ""}
        onChange={(event) => props.onChange(event.target.value)}
      >
        {!known && <option value="">Choose a version</option>}
        {props.versions.map((version) => (
          <option key={version.id} value={version.id}>
            {versionName(version)}, {formatDate(version.created_at)}
          </option>
        ))}
      </select>
    </label>
  );
}

function Warnings({ version }: { version: ComparedVersion }) {
  if (version.issues.length === 0) return null;
  const kinds = [...new Set(version.issues.map((issue) => issue.kind))];
  return (
    <details className="notice warning" open={kinds.some((kind) => SERIOUS.has(kind))}>
      <summary>
        {count(kinds.length, "warning")} about {versionName(version)}
      </summary>
      <ul>
        {kinds.map((kind) => {
          const places = version.issues.filter((issue) => issue.kind === kind);
          const more = places.length - SHOWN_PLACES;
          return (
            <li key={kind}>
              {ISSUES[kind]}{" "}
              <span className="quiet">
                {places
                  .slice(0, SHOWN_PLACES)
                  .map((issue) => placeName(version.source_format, issue.line))
                  .join(", ")}
                {more > 0 && ` and ${more.toLocaleString("en")} more`}
              </span>
            </li>
          );
        })}
      </ul>
    </details>
  );
}
