import type { Comparison, Row } from "@/lib/types";

import type { Question } from "./use-ask-all";

/** What to send to ask the AI about a row. Null if that is not offered for it. */
export function questionOf(comparison: Comparison, row: Row): Question | null {
  const [old, later] = [row.old[0], row.new[0]];
  if (!row.can_ask || !old || !later) return null;
  return { old: comparison.old.id, new: comparison.new.id, old_place: old.place, new_place: later.place };
}
