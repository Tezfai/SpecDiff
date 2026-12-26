"use client";

import Link from "next/link";

import { fileAddress, type Source, type Step, type Version } from "@/lib/api";
import { CHANGED_GROUPS, describe, GROUPS, totals } from "@/lib/outcomes";
import { count, formatDate, visible } from "@/lib/text";
import { useApi } from "@/lib/use-api";

import { ChangesBar } from "../../changes-bar";
import { Failure } from "../../failure";
import { Upload } from "../../upload";

export function DocumentScreen({ id }: { id: string }) {
  const path = `/sources/${encodeURIComponent(id)}`;
  const source = useApi<Source>(path, { keep: true });
  const history = useApi<Step[]>(`${path}/history`, { keep: true });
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

  const { name, versions } = source.data;
  const current = versions.at(-1);
  const summary = {
    id: source.data.id,
    name,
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
        <h1>{visible(name)}</h1>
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
      <Upload
        documents={[summary]}
        into={summary}
        onSaved={() => {
          source.reload();
          history.reload();
        }}
      />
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
    </div>
  );
}

function History(props: { source: string; versions: Version[]; steps: Step[] | undefined }) {
  const { source, versions, steps } = props;
  const changes = new Map(steps?.map((step) => [step.new, { ...step, groups: totals(step.outcomes) }]));
  const most = Math.max(
    1,
    ...[...changes.values()].map(({ groups }) =>
      CHANGED_GROUPS.reduce((sum, group) => sum + groups[group], 0),
    ),
  );
  const shown = CHANGED_GROUPS.filter((group) =>
    [...changes.values()].some(({ groups }) => groups[group] > 0),
  );
  return (
    <>
      {shown.length > 0 && (
        <ul className="legend" aria-label="Colors">
          {shown.map((group) => (
            <li key={group}>
              <span className={`swatch ${group}`} aria-hidden="true" />
              {GROUPS[group].label}
            </li>
          ))}
        </ul>
      )}
      <table className="table history">
        <thead>
          <tr>
            <th scope="col">Version</th>
            <th scope="col">Passages changed since the version before</th>
            <th scope="col" className="numeric">
              Requirements
            </th>
            <th scope="col">File</th>
          </tr>
        </thead>
        <tbody>
          {versions.toReversed().map((version, index) => {
            const number = versions.length - index;
            const change = changes.get(version.id);
            const before = versions[number - 2];
            return (
              <tr key={version.id}>
                <th scope="row">
                  Version {number}
                  {index === 0 && ", current"}
                  <span className="quiet">{formatDate(version.created_at)}</span>
                </th>
                <td data-label="Changes">
                  {!before ? (
                    <span className="quiet">First version</span>
                  ) : (
                    <Link
                      href={`/compare?${new URLSearchParams({ source, old: before.id, new: version.id })}`}
                      className="change-link"
                      aria-label={`See changes in version ${number}${change ? `: ${describe(change.groups)}` : ""}`}
                    >
                      {change && <ChangesBar groups={change.groups} most={most} />}
                      <span>{change ? describe(change.groups) : steps ? "See changes" : "Comparing…"}</span>
                    </Link>
                  )}
                </td>
                <td data-label="Requirements" className="numeric">
                  {version.requirement_count.toLocaleString("en")}
                </td>
                <td data-label="File">
                  <a
                    href={fileAddress(version.id)}
                    download
                    aria-label={`Download version ${number}: ${visible(version.filename ?? "unnamed file")}`}
                  >
                    {visible(version.filename ?? "Unnamed file")}
                  </a>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
  );
}
