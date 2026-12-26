import { createContext, useContext } from "react";

import type { Format, Quote } from "@/lib/api";
import { placeName, visible } from "@/lib/text";

/** The format of both versions, because it decides whether places are lines or paragraphs. */
export const Formats = createContext<Record<"old" | "new", Format>>({ old: "text", new: "text" });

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
