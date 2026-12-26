"use client";

import { useContext } from "react";

import { placeName, visible } from "@/lib/text";
import type { Excerpt, Link, Part, Passage, Row } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { Failure } from "../failure";
import { Formats, nameOf } from "./quoted";

/** Why the passages of a row were matched, and where they stand in both documents. */
export function Evidence(props: { row: Row; versions: Record<"old" | "new", { id: string; name: string }> }) {
  const { row, versions } = props;
  return (
    <>
      {!row.same_text && row.old[0] && row.new[0] && <Reasons row={row} />}
      {(["old", "new"] as const).map((side) => (
        <div key={side}>
          {row[side].map((passage) => (
            <SourceView
              key={passage.place}
              version={versions[side].id}
              name={versions[side].name}
              passage={passage}
              side={side}
            />
          ))}
        </div>
      ))}
    </>
  );
}

function Reasons({ row }: { row: Row }) {
  const formats = useContext(Formats);
  const percent = (value: number | null) =>
    value === null ? "Nothing to compare" : `${Math.round(value * 100)}%`;
  const label = (link: Link) =>
    link.signals.label === null ? "Nothing to compare" : link.signals.label ? "Yes" : "No";
  return (
    <section className="reasons">
      <h3>Why these were matched</h3>
      {row.links.length === 0 && <p>Most of the text right below these two headings belongs together.</p>}
      {row.links.map((link) => {
        const before = row.old.find((item) => item.place === link.old);
        const after = row.new.find((item) => item.place === link.new);
        return (
          <div key={`${link.old} ${link.new}`}>
            {row.links.length > 1 && before && after && (
              <h4>
                {nameOf(before, formats.old)} and {nameOf(after, formats.new)}
              </h4>
            )}
            <dl>
              <div>
                <dt>Shared words</dt>
                <dd>{percent(link.signals.words)}</dd>
              </div>
              <div>
                <dt>Similar surroundings</dt>
                <dd>{percent(link.signals.context)}</dd>
              </div>
              <div>
                <dt>Shared amounts</dt>
                <dd>{percent(link.signals.values)}</dd>
              </div>
              <div>
                <dt>Same label</dt>
                <dd>{label(link)}</dd>
              </div>
            </dl>
          </div>
        );
      })}
      {row.links.length > 0 && (
        <p className="quiet">Rare words count more. These numbers are not the chance that a match is right.</p>
      )}
    </section>
  );
}

function SourceView(props: {
  version: string;
  name: string;
  passage: Passage;
  side: "old" | "new";
}) {
  const { line_start: first, line_end: last, position } = props.passage;
  const { data, error, reload } = useApi<Excerpt>(
    position === null
      ? `/versions/${props.version}/lines?first=${first}&last=${last}`
      : `/versions/${props.version}/requirements/${position}/source`,
  );
  const place = `${props.name}, ${placeName(useContext(Formats)[props.side], first, last)}`;
  return (
    <figure className={`source ${props.side}`}>
      <figcaption>{place}</figcaption>
      {error ? (
        <Failure message={error} retry={reload} />
      ) : data ? (
        <SourceLines excerpt={data} label={`Source in the ${props.side === "old" ? "earlier" : "later"} version: ${place}`} />
      ) : (
        <p role="status">Loading source…</p>
      )}
    </figure>
  );
}

function SourceLines({ excerpt, label }: { excerpt: Excerpt; label: string }) {
  const lines: Part[][] = [[]];
  for (const [text, changed] of [
    [excerpt.before, false],
    [excerpt.text, true],
    [excerpt.after, false],
  ] as const) {
    text.split(/\r\n|\r|\n/).forEach((piece, index) => {
      if (index > 0) lines.push([]);
      if (piece) lines.at(-1)?.push({ text: piece, changed });
    });
  }
  return (
    <pre tabIndex={0} role="region" aria-label={label}>
      {lines.map((parts, index) => (
        <code key={index}>
          <span className="line">{excerpt.first_line + index}</span>
          <span>
            {parts.map((part, position) =>
              part.changed ? (
                <mark key={position}>{visible(part.text)}</mark>
              ) : (
                <span key={position}>{visible(part.text)}</span>
              ),
            )}
            {"\n"}
          </span>
        </code>
      ))}
    </pre>
  );
}
