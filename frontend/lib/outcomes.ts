import { count } from "./text";
import type { Outcome, Outcomes, Row } from "./types";

/** Outcomes that ask the same of a reader. The order is that of the bars and the filters. */
export const GROUPS = {
  meaning: { label: "Changed meaning", outcomes: ["material"] },
  check: { label: "To check", outcomes: ["uncertain", "unclear", "split", "merge"] },
  added: { label: "Added", outcomes: ["added"] },
  removed: { label: "Removed", outcomes: ["removed"] },
  minor: { label: "Minor edits", outcomes: ["reworded", "version", "details"] },
  same: { label: "Unchanged", outcomes: ["same"] },
} as const satisfies Record<string, { label: string; outcomes: readonly Outcome[] }>;

export type Group = keyof typeof GROUPS;

export const ALL_GROUPS = Object.keys(GROUPS) as Group[];
export const CHANGED_GROUPS = ALL_GROUPS.filter((group) => group !== "same");

const GROUP_OF = Object.fromEntries(
  ALL_GROUPS.flatMap((group) => GROUPS[group].outcomes.map((outcome) => [outcome, group])),
) as Record<Outcome, Group>;

export function groupOf(row: Row): Group {
  return GROUP_OF[row.outcome];
}

export function totals(outcomes: Outcomes): Record<Group, number> {
  const result = Object.fromEntries(ALL_GROUPS.map((group) => [group, 0])) as Record<Group, number>;
  for (const [outcome, number] of Object.entries(outcomes)) {
    result[GROUP_OF[outcome as Outcome]] += number;
  }
  return result;
}

/** Such as “2 changed meaning, 1 added”. */
export function describe(groups: Record<Group, number>): string {
  const parts = CHANGED_GROUPS.filter((group) => groups[group] > 0).map((group) =>
    group === "minor"
      ? count(groups.minor, "minor edit")
      : `${groups[group].toLocaleString("en")} ${GROUPS[group].label.toLowerCase()}`,
  );
  return parts.join(", ") || "No changes";
}
