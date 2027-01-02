import type { SourceSummary } from "./types";

/** The folders that are in use, by name, with how many documents each has. */
export function foldersOf(documents: SourceSummary[]): { name: string; documents: number }[] {
  const counts = new Map<string, number>();
  for (const { folder } of documents) {
    if (folder !== null) counts.set(folder, (counts.get(folder) ?? 0) + 1);
  }
  return [...counts]
    .map(([name, documents]) => ({ name, documents }))
    .sort((a, b) => a.name.localeCompare(b.name, "en"));
}
