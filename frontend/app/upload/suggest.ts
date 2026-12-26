import { count, formatDay, visible } from "@/lib/text";
import type { Copy, Recognized, SourceSummary, Suggestion } from "@/lib/types";

/** What a file is: a new version of a stored document, or a new document. */
export type Choice = { kind: "replace"; source: string } | { kind: "new" } | null;

/** The document whose current version is exactly this file. Then there is nothing to save. */
export function currentCopy(found: Recognized, into?: SourceSummary): Copy | undefined {
  const copies = found.copies.filter((copy) => copy.is_current);
  return copies.find((copy) => copy.source_id === into?.id) ?? copies[0];
}

/** The document that this file can take back to an earlier text. */
function earlierCopy(found: Recognized, into?: SourceSummary): Copy | undefined {
  return found.copies.find((copy) => !copy.is_current && (!into || copy.source_id === into.id));
}

/** What to choose for a person at first. Null if they have to decide themselves. */
export function suggest(found: Recognized, into?: SourceSummary): Choice {
  const earlier = earlierCopy(found, into);
  if (earlier) return { kind: "replace", source: earlier.source_id };
  if (into) {
    const fits = found.suggestions.some((other) => other.source_id === into.id);
    return fits && !betterThan(into, found) ? { kind: "replace", source: into.id } : null;
  }
  const first = found.suggestions[0];
  if (found.decision === "match" && first) return { kind: "replace", source: first.source_id };
  return found.decision === "new" ? { kind: "new" } : null;
}

/** The document that this file replaces, if that is clearly not the one it was uploaded to. */
export function betterThan(into: SourceSummary, found: Recognized): Suggestion | undefined {
  const first = found.suggestions[0];
  return found.decision === "match" && first?.source_id !== into.id ? first : undefined;
}

export function isSame(first: Choice, second: Choice): boolean {
  return first?.kind === "replace" && second?.kind === "replace"
    ? first.source === second.source
    : first?.kind === second?.kind;
}

/** The question above the choices. */
export function explain(found: Recognized, into?: SourceSummary): string {
  const earlier = earlierCopy(found, into);
  if (earlier) {
    return `This exact file is an earlier version of “${visible(earlier.name)}”. Save it to make it the current version again.`;
  }
  const first = found.suggestions[0];
  if (into) {
    const better = betterThan(into, found);
    if (better) return `This looks like a new version of “${visible(better.name)}” instead. What is it?`;
    return found.suggestions.some((other) => other.source_id === into.id)
      ? "Save this file as"
      : `This file has little in common with “${visible(into.name)}”. What is it?`;
  }
  if (!first) return "No stored document looks like this one, so it seems to be new.";
  return found.decision === "match"
    ? `This looks like a new version of “${visible(first.name)}”.`
    : "This is similar to a stored document, but SpecDiff is not sure. What is it?";
}

/** Why a document is suggested, in facts. */
export function evidence(other: Suggestion): string {
  const name = other.same_name ? "The names match." : "The names differ.";
  const file = `Current version: ${visible(other.filename ?? "unnamed file")}, ${formatDay(other.created_at)}.`;
  return `${other.shared} of ${count(other.total, "passage")} are the same or nearly the same. ${name} ${file}`;
}
