import Link from "next/link";

import { fileAddress } from "@/lib/api";
import { CHANGED_GROUPS, describe, GROUPS, totals } from "@/lib/outcomes";
import { formatDate, visible } from "@/lib/text";
import type { Step, Version } from "@/lib/types";

import { ChangesBar } from "../../changes-bar";

/** All versions of a document, the newest first, with what each one changed. */
export function History(props: { source: string; versions: Version[]; steps: Step[] | undefined }) {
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
                      aria-label={
                        change || steps
                          ? `See changes in version ${number}${change ? `: ${describe(change.groups)}` : ""}`
                          : `Comparing… version ${number}`
                      }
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
