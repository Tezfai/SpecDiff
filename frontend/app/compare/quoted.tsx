import { createContext, useContext } from "react";

import { placeName, visible, type Places } from "@/lib/text";
import type { Passage, Quote } from "@/lib/types";

const LINES: Places = { source_format: "text", pages: [] };

/** The format of both versions, because it decides whether places are lines, paragraphs or pages. */
export const Formats = createContext<Record<"old" | "new", Places>>({ old: LINES, new: LINES });

/** What to call a passage: its own label, or else its place. */
export function nameOf(passage: Passage, places: Places): string {
  const word = places.source_format === "pdf" ? "on" : "in";
  return visible(passage.label ?? `text ${word} ${placeName(places, passage.line_start)}`);
}

/** Exact words of one version, with their place in the document. */
export function Quoted(props: { quote: Quote; side: "old" | "new"; marked: boolean }) {
  const Tag = !props.marked ? "span" : props.side === "old" ? "del" : "ins";
  const places = useContext(Formats)[props.side];
  const { text, line_start: first, line_end: last } = props.quote;
  return (
    <>
      <Tag>{visible(text)}</Tag>{" "}
      <span className="quiet">({placeName(places, first, last)})</span>
    </>
  );
}
