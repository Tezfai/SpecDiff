"use client";

import Link from "next/link";

import { fileAddress } from "@/lib/api";
import { count, formatDate, visible } from "@/lib/text";
import type { Source, Step } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { DocumentMissing, Failure } from "../../failure";
import { Upload } from "../../upload/upload";
import { useMayEdit } from "../../session";
import { DocumentFolder } from "./document-folder";
import { DocumentName } from "./document-name";
import { DocumentRemoval } from "./document-removal";
import { History } from "./history";

export function DocumentScreen({ id }: { id: string }) {
  const mayEdit = useMayEdit();
  const path = `/sources/${encodeURIComponent(id)}`;
  const source = useApi<Source>(path, { keep: true });
  const history = useApi<Step[]>(`${path}/history`, { keep: true });
  if (source.error) return <DocumentMissing source={source} />;
  if (!source.data) {
    return (
      <div className="page">
        <p role="status">Loading document…</p>
      </div>
    );
  }

  const { name, folder, versions } = source.data;
  const current = versions.at(-1);
  const summary = {
    id: source.data.id,
    name,
    folder,
    version_count: versions.length,
    updated_at: current?.created_at ?? "",
    current: current ?? null,
  };
  return (
    <div className="page">
      <header className="head">
        <nav aria-label="Breadcrumb" className="crumbs">
          <Link href="/">Documents</Link>
        </nav>
        <DocumentName id={id} name={name} onRenamed={source.reload} />
        <DocumentFolder id={id} folder={folder} onMoved={source.reload} />
        {current && (
          <p className="lead">
            Current version: {visible(current.filename ?? "unnamed file")}, stored{" "}
            {formatDate(current.created_at)}, with {count(current.requirement_count, "requirement")}.
          </p>
        )}
        {current && (
          <p className="links">
            {versions.length > 1 && <Link href={`/compare?source=${id}`}>Compare versions</Link>}
            <a href={fileAddress(current.id)} download>
              Download current file
            </a>
          </p>
        )}
      </header>
      {mayEdit && (
        <Upload
          documents={[summary]}
          into={summary}
          onSaved={() => {
            source.reload();
            history.reload();
          }}
        />
      )}
      <section aria-labelledby="history" className="block">
        <h2 id="history">History</h2>
        {versions.length === 0 ? (
          <p className="empty">No version is stored yet. Upload the first one above.</p>
        ) : (
          <>
            {history.error && <Failure message={history.error} retry={history.reload} />}
            <History source={id} versions={versions} steps={history.data} />
          </>
        )}
      </section>
      <DocumentRemoval id={id} name={name} versions={versions.length} />
    </div>
  );
}
