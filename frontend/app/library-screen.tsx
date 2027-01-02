"use client";

import Link from "next/link";
import { useState } from "react";

import { foldersOf } from "@/lib/folders";
import { describe, totals } from "@/lib/outcomes";
import { formatDay, visible } from "@/lib/text";
import type { SourceSummary, Step } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { ChangesBar } from "./changes-bar";
import { Failure } from "./failure";
import { useMayEdit } from "./session";
import { Upload } from "./upload/upload";

export function LibraryScreen() {
  const { data, error, reload } = useApi<SourceSummary[]>("/sources", { keep: true });
  const mayEdit = useMayEdit();
  return (
    <div className="page">
      <header className="head">
        <h1>Documents</h1>
        <p className="lead">
          Keep the current version of every document here. When one changes, upload the new file.
          SpecDiff finds the document it replaces and shows what changed.
        </p>
      </header>
      {mayEdit && <Upload documents={data ?? []} onSaved={reload} />}
      <section aria-labelledby="stored" className="block">
        <h2 id="stored">Stored documents</h2>
        {error ? (
          <Failure message={error} retry={reload} />
        ) : !data ? (
          <p role="status">Loading documents…</p>
        ) : data.length === 0 ? (
          <p className="empty">
            Nothing is stored yet. Start with the documents that are valid today. You can choose
            several files at once.
          </p>
        ) : (
          <Documents documents={data} />
        )}
      </section>
    </div>
  );
}

/** All documents, or only those of one folder. */
function Documents({ documents }: { documents: SourceSummary[] }) {
  const [chosen, setChosen] = useState<string | null>(null); // "" means those without a folder.
  const folders = foldersOf(documents);
  if (folders.length === 0) return <DocumentTable documents={documents} />;

  const loose = documents.filter((item) => item.folder === null).length;
  const options = [
    { key: null, label: "All", documents: documents.length },
    ...folders.map((item) => ({ key: item.name, label: visible(item.name), documents: item.documents })),
    ...(loose > 0 ? [{ key: "", label: "In no folder", documents: loose }] : []),
  ];
  // The last document of a folder may have left it.
  const current = options.some((option) => option.key === chosen) ? chosen : null;
  return (
    <>
      <div className="filters" role="group" aria-label="Folders">
        {options.map((option) => (
          <button
            type="button"
            key={option.key ?? "all folders"}
            aria-pressed={current === option.key}
            onClick={() => setChosen(option.key)}
          >
            {option.label} <span className="number">{option.documents.toLocaleString("en")}</span>
          </button>
        ))}
      </div>
      <DocumentTable
        documents={documents.filter((item) => current === null || (item.folder ?? "") === current)}
      />
    </>
  );
}

function DocumentTable({ documents }: { documents: SourceSummary[] }) {
  return (
    <table className="table documents">
      <thead>
        <tr>
          <th scope="col">Document</th>
          <th scope="col">Current version</th>
          <th scope="col">Latest change</th>
          <th scope="col" className="numeric">
            Versions
          </th>
        </tr>
      </thead>
      <tbody>
        {documents.map((item) => (
          <tr key={item.id}>
            <th scope="row">
              <Link href={`/documents/${item.id}`}>{visible(item.name)}</Link>
              {item.folder !== null && <span className="quiet">{visible(item.folder)}</span>}
            </th>
            <td data-label="Current version">
              {item.current ? (
                <>
                  {visible(item.current.filename ?? "Unnamed file")}
                  <span className="quiet">{formatDay(item.current.created_at)}</span>
                </>
              ) : (
                <span className="quiet">No file yet</span>
              )}
            </td>
            <td data-label="Latest change">
              {item.version_count > 1 && item.current ? (
                <LatestChange key={item.current.id} source={item.id} name={visible(item.name)} />
              ) : (
                <span className="quiet">{item.current ? "First version" : "None"}</span>
              )}
            </td>
            <td data-label="Versions" className="numeric">
              {item.version_count.toLocaleString("en")}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function LatestChange({ source, name }: { source: string; name: string }) {
  const { data, error } = useApi<Step[]>(`/sources/${source}/history?steps=1`);
  if (error) return <span className="quiet">Could not be compared</span>;
  const step = data?.[0];
  if (!step) return <span className="quiet">Comparing…</span>;
  const groups = totals(step.outcomes);
  return (
    <Link
      href={`/compare?${new URLSearchParams({ source, old: step.old, new: step.new })}`}
      className="change-link"
      aria-label={`Latest change of ${name}: ${describe(groups)}`}
    >
      <ChangesBar groups={groups} most={0} />
      <span>{describe(groups)}</span>
    </Link>
  );
}
