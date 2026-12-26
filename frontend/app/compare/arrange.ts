import type { Passage, Row } from "@/lib/types";
import { visible } from "@/lib/text";

/** The headings above a row. The title of the document is above every row, so it is left out. */
function sectionOf(row: Row, title: string | undefined): string {
  const path = (row.new[0] ?? row.old[0])?.heading_path ?? [];
  return (path[0] === title ? path.slice(1) : path).map(visible).join(" / ");
}

export function titleOf(rows: Row[], side: "old" | "new"): string | undefined {
  const tops = new Set(rows.flatMap((row) => row[side].map((item) => item.heading_path[0])));
  tops.delete(undefined); // Text above the title.
  return tops.size === 1 ? [...tops][0] : undefined;
}

export type Piece =
  | { kind: "section"; title: string; key: string }
  | { kind: "gap"; rows: Row[]; key: string }
  | { kind: "row"; row: Row; key: string };

export const keyOf = (row: Row) =>
  [row.old, row.new].map((side) => side.map((item) => item.place).join("+")).join(" ");

/** Put the document's own headings above its rows, and fold unchanged text between changes. */
export function arrange(rows: Row[], fold: boolean, title: string | undefined): Piece[] {
  const pieces: Piece[] = [];
  let section: string | null = "";
  let gap: Row[] = [];
  const closeGap = () => {
    if (gap[0]) pieces.push({ kind: "gap", rows: gap, key: `gap ${keyOf(gap[0])}` });
    gap = [];
  };
  for (const row of rows) {
    if (fold && row.outcome === "same") {
      gap.push(row);
      continue;
    }
    closeGap();
    const key = keyOf(row);
    if ([...row.old, ...row.new].some((item) => item.kind === "heading")) {
      section = null; // A heading starts a section of its own.
      pieces.push({ kind: "row", row, key });
      continue;
    }
    const name = sectionOf(row, title);
    if (name !== section) pieces.push({ kind: "section", title: name, key: `section ${key}` });
    section = name;
    pieces.push({ kind: "row", row, key });
  }
  closeGap();
  return pieces;
}

const sections = (old: Passage[], later: Passage[]) => JSON.stringify([old[0]?.text, later[0]?.text]);

/** The headings that got a new name, so that what is below them did not move. */
export function renamedSections(rows: Row[]): Set<string> {
  const pairs = rows.filter((row) => row.old[0]?.kind === "heading" && row.new[0] !== undefined);
  return new Set(pairs.map((row) => sections(row.old, row.new)));
}

/** Whether the two sides are in different sections, so that each must name its own. */
export function isMoved(row: Row, renamed: Set<string>): boolean {
  const all = new Set([...row.old, ...row.new].map((passage) => passage.heading_path.at(-1)));
  const places = [row.old, row.new].map((side) => side[0]?.heading_path.at(-1));
  return all.size > 1 && !(all.size === 2 && renamed.has(JSON.stringify(places)));
}
