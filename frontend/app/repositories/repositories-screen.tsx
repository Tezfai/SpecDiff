"use client";

import { useEffect } from "react";

import { lookForCommits } from "@/lib/api";
import { count, formatDay, visible } from "@/lib/text";
import type { Followed, Repositories, Repository } from "@/lib/types";
import { useAction } from "@/lib/use-action";
import { useApi } from "@/lib/use-api";

import { Failure } from "../failure";
import { useMayEdit } from "../session";
import { AddRepository } from "./add-repository";

const LOOK_EVERY = 1500; // Milliseconds, while something is being loaded.

type Row = { id: string; name: string; stored: Repository | null; followed: Followed | null };

/** Repositories on GitHub and on this computer in one list, by name. */
function arrange({ items, followed }: Repositories): Row[] {
  const rows: Row[] = followed.map((item) => ({
    id: item.id,
    name: item.name,
    stored: items.find((other) => other.id === item.id) ?? null,
    followed: item,
  }));
  for (const item of items) {
    if (!followed.some((other) => other.id === item.id)) {
      rows.push({ id: item.id, name: item.name, stored: item, followed: null });
    }
  }
  return rows.sort((a, b) => a.name.localeCompare(b.name, "en"));
}

export function RepositoriesScreen() {
  const { data, error, reload } = useApi<Repositories>("/repositories", { keep: true });

  useEffect(() => {
    if (!data?.followed.some((item) => item.is_waiting)) return;
    const timer = setTimeout(reload, LOOK_EVERY);
    return () => clearTimeout(timer);
  }, [data, reload]);

  const mayEdit = useMayEdit();
  const rows = data ? arrange(data) : [];
  return (
    <div className="page">
      <header className="head">
        <h1>Repositories</h1>
        <p className="lead">
          The code, tests and documents that SpecDiff searches when a requirement changes. It reads the newest
          commit and never changes anything.
        </p>
      </header>
      {mayEdit && (
        <div className="block">
          <AddRepository canAddPrivate={data?.can_add_private ?? false} onAdded={reload} />
        </div>
      )}
      <section aria-labelledby="stored" className="block">
        <h2 id="stored">Added repositories</h2>
        {error ? (
          <Failure message={error} retry={reload} />
        ) : !data ? (
          <p role="status">Loading repositories…</p>
        ) : rows.length === 0 ? (
          <p className="empty">Nothing is added yet. Without a repository, SpecDiff only compares documents.</p>
        ) : (
          <RepositoryTable rows={rows} onLook={reload} />
        )}
      </section>
      <section aria-labelledby="local" className="block">
        <h2 id="local">Repositories on this computer</h2>
        <p>
          Add the folder of a Git repository with this command, and run it again after new commits. This also works for
          a private one:
        </p>
        <p>
          <code className="command">python -m uv run --project backend python scripts/add_repository.py FOLDER</code>
        </p>
      </section>
    </div>
  );
}

function RepositoryTable({ rows, onLook }: { rows: Row[]; onLook: () => void }) {
  return (
    <table className="table repositories">
      <thead>
        <tr>
          <th scope="col">Repository</th>
          <th scope="col">Searched commit</th>
          <th scope="col">New commits</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(({ id, name, stored, followed }) => (
          <tr key={id}>
            <th scope="row">
              {followed ? <a href={followed.address}>{visible(name)}</a> : visible(name)}
              <span className="quiet">{followed ? (followed.is_private ? "Private, on GitHub" : "On GitHub") : "On this computer"}</span>
            </th>
            <td data-label="Searched commit">
              {stored ? (
                <>
                  <code>{stored.commit_sha.slice(0, 10)}</code>
                  <span className="quiet">
                    {count(stored.file_count, "file")}
                    {stored.skipped_count > 0 && `, ${stored.skipped_count.toLocaleString("en")} not readable as text`}
                  </span>
                </>
              ) : (
                <span className="quiet">None yet</span>
              )}
            </td>
            <td data-label="New commits">
              {followed ? (
                <Freshness followed={followed} stored={stored} onLook={onLook} />
              ) : (
                <span className="quiet">Run the command below after new commits</span>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function describeTrouble(followed: Followed): string | null {
  if (followed.is_overdue) return "Nothing is being loaded right now. Check that the SpecDiff worker is running.";
  if (followed.problem && followed.is_waiting) return `${followed.problem} SpecDiff tries again by itself.`;
  return followed.problem;
}

function Freshness(props: { followed: Followed; stored: Repository | null; onLook: () => void }) {
  const { followed, stored, onLook } = props;
  const { busy, problem, run } = useAction();
  const isWaiting = followed.is_waiting || busy;
  const mayEdit = useMayEdit();
  const trouble = problem ?? describeTrouble(followed);
  const calm = isWaiting
    ? stored
      ? "Looking for new commits…"
      : "Loading its files…"
    : stored
      ? `Last checked ${formatDay(stored.seen_at)}`
      : "Not loaded yet";
  return (
    <div className="freshness">
      <p role="status" className={trouble ? "trouble" : "quiet"}>
        {trouble ?? calm}
      </p>
      {mayEdit && (
        <button
          type="button"
          aria-disabled={isWaiting}
          aria-label={`Check now for new commits in ${visible(followed.name)}`}
          onClick={() => {
            if (isWaiting) return;
            void run(async () => {
              await lookForCommits(followed.id);
              onLook();
            });
          }}
        >
          Check now
        </button>
      )}
    </div>
  );
}
