import type { ComparedVersion } from "./types";

const HIDDEN_DIRECTION_MARKS = /[\u202a-\u202e\u2066-\u2069]/g;

/** Reveal characters that could make a document look different from what it says. */
export function visible(text: string): string {
  return text.replace(
    HIDDEN_DIRECTION_MARKS,
    (mark) => `[U+${mark.charCodeAt(0).toString(16).toUpperCase()}]`,
  );
}

const DATE = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" });
const DAY = new Intl.DateTimeFormat("en", { dateStyle: "medium" });

export function formatDate(value: string): string {
  return DATE.format(new Date(value));
}

export function formatDay(value: string): string {
  // A date without a time is the same day everywhere, but `Date` reads it as midnight in UTC.
  return DAY.format(new Date(value.length === 10 ? `${value}T00:00` : value));
}

/** Whole numbers, because the tests are too small for more. Only a complete result is 100%. */
export function percent(share: number): string {
  return `${share < 1 ? Math.min(99, Math.round(share * 100)) : 100}%`;
}

/** Very small amounts keep their first digits, because one call can cost less than a cent. */
export function money(dollars: number | string): string {
  const value = Number(dollars);
  const isTiny = value > 0 && value < 0.1;
  return value.toLocaleString("en", {
    style: "currency",
    currency: "USD",
    ...(isTiny ? { maximumSignificantDigits: 2 } : { maximumFractionDigits: 2 }),
  });
}

/** What decides how places in a document are called. */
export type Places = Pick<ComparedVersion, "source_format" | "pages">;

/** Name a place in a document. Word files have no fixed lines, so their paragraphs are counted. */
export function placeName(places: Places, first: number, last = first): string {
  if (places.source_format === "pdf") {
    first = pageOf(places.pages, first);
    last = pageOf(places.pages, last);
  }
  const unit = { word: "paragraph", pdf: "page", text: "line", markdown: "line" }[places.source_format];
  return first === last ? `${unit} ${first}` : `${unit}s ${first} to ${last}`;
}

function pageOf(pages: number[], line: number): number {
  return Math.max(1, pages.filter((start) => start <= line).length);
}

export function count(number: number, one: string, many = `${one}s`): string {
  return `${number.toLocaleString("en")} ${number === 1 ? one : many}`;
}
