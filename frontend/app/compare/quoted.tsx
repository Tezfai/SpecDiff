import { createContext, useContext } from "react";

import { placeName, visible } from "@/lib/text";
import type { Format, Passage, Quote } from "@/lib/types";

/** The format of both versions, because it decides whether places are lines or paragraphs. */
export const Formats = createContext<Record<"old" | "new", Format>>({ old: "text", new: "text" });

/** What to call a passage: its own label, or else its place. */
export function nameOf(passage: Passage, format: Format): string {
  return visible(passage.label ?? `text in ${placeName(format, passage.line_start)}`);
}

/** Exact words of one version, with their place in the document. */
export function Quoted(props: { quote: Quote; side: "old" | "new"; marked: boolean }) {
  const Tag = !props.marked ? "span" : props.side === "old" ? "del" : "ins";
  const format = useContext(Formats)[props.side];
  const { text, line_start: first, line_end: last } = props.quote;
  return (
    <>
      <Tag>{visible(text)}</Tag>{" "}
      <span className="quiet">({placeName(format, first, last)})</span>
    </>
  );
}
