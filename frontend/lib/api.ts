/** Types and calls for the backend API. Keep the types equal to `backend/src/specdiff/api.py`. */

/** Kinds of file that can be uploaded. A Word file is packed and can hold pictures. */
export const FILE_LIMITS: Record<string, number> = {
  ".docx": 10_000_000,
  ".md": 500_000,
  ".markdown": 500_000,
  ".txt": 500_000,
};

export type Version = {
  id: string;
  filename: string | null;
  created_at: string;
  size_bytes: number;
  requirement_count: number;
};

export type SourceSummary = {
  id: string;
  name: string;
  version_count: number;
  updated_at: string;
  current: Version | null;
};

export type Source = { id: string; name: string; versions: Version[] };

/** A stored document that a new file may replace, and the evidence. */
export type Suggestion = {
  source_id: string;
  name: string;
  version_id: string;
  filename: string | null;
  created_at: string;
  shared: number;
  total: number;
  same_name: boolean;
};

export type Recognized = {
  decision: "match" | "unsure" | "new";
  suggestions: Suggestion[];
  copies: { source_id: string; name: string; version_id: string; is_current: boolean }[];
  title: string | null;
  passage_count: number;
  requirement_count: number;
  unreadable: string[];
};

export type Outcome =
  | "uncertain"
  | "unclear"
  | "material"
  | "added"
  | "removed"
  | "split"
  | "merge"
  | "reworded"
  | "details"
  | "same";

export type Outcomes = Partial<Record<Outcome, number>>;

export type Step = { old: string; new: string; outcomes: Outcomes };

/** A requirement, or other text of a document. Only requirements have a position. */
export type Passage = {
  place: number;
  position: number | null;
  kind: "requirement" | "text" | "heading";
  label: string | null;
  title: string | null;
  heading_path: string[];
  text: string;
  line_start: number;
  line_end: number;
};

export type Part = { text: string; changed: boolean };

/** Evidence for one match, from 0 to 1. These are not probabilities. Null: nothing to compare. */
export type Signals = {
  words: number;
  context: number | null;
  values: number | null;
  label: number | null;
};

export type Link = { old: number; new: number; score: number; signals: Signals };

/** Exact words of one version and where they are in the document. */
export type Quote = {
  text: string;
  char_start: number;
  char_end: number;
  line_start: number;
  line_end: number;
};

/** Old is null if something was added, new if it was removed. */
export type Difference = {
  kind: "amount" | "strength" | "negation" | "condition" | "exception" | "obligation";
  old: Quote | null;
  new: Quote | null;
  material: boolean;
  direction: "higher" | "lower" | "stronger" | "weaker" | null;
};

/** The quotes are facts. The verdict is what rules conclude from them. */
export type Assessment = {
  verdict: "material" | "non_material" | "uncertain";
  differences: Difference[];
  explained: boolean;
};

/** What a model answered. Only the quotes are facts, because the server found them in the text. */
export type Judgement = {
  verdict: "material" | "non_material" | "uncertain";
  change_types: ChangeType[];
  old: Quote[];
  new: Quote[];
};

export type ChangeType =
  | "threshold_tightened"
  | "threshold_relaxed"
  | "modality_strengthened"
  | "modality_weakened"
  | "scope_changed"
  | "condition_changed"
  | "exception_added"
  | "exception_removed"
  | "behavior_added"
  | "behavior_removed"
  | "clarification_only";

export type Row = {
  outcome: Outcome;
  relation: "same" | "split" | "merge" | "added" | "removed" | "uncertain";
  same_text: boolean;
  details: ("label" | "title" | "place" | "markup")[];
  old: Passage[];
  new: Passage[];
  links: Link[];
  old_parts: Part[] | null;
  new_parts: Part[] | null;
  assessment: Assessment | null;
  can_ask: boolean;
  judgement: Judgement | null;
};

export type Issue = {
  kind:
    | "duplicate_label"
    | "empty_requirement"
    | "skipped_text"
    | "tracked_changes"
    | "hidden_text"
    | "struck_text"
    | "unread_content";
  line: number;
};

export type Format = "markdown" | "text" | "word";

export type ComparedVersion = {
  id: string;
  filename: string | null;
  source_format: Format;
  issues: Issue[];
};

export type Model = { provider: string; model: string; calls_left: number };

export type Comparison = {
  old: ComparedVersion;
  new: ComparedVersion;
  rows: Row[];
  complete: boolean;
  milliseconds: number;
  model: Model | null;
};

/** A Git repository that was added with `scripts/add_repository.py`, at its newest stored commit. */
export type Repository = {
  id: string;
  name: string;
  snapshot_id: string;
  commit_sha: string;
  created_at: string;
  file_count: number;
  skipped_count: number;
};

/** A piece of a file. Its text and lines are exact. That it is affected is only a guess. */
export type Found = {
  chunk_id: string;
  file_id: string;
  path: string;
  line_start: number;
  line_end: number;
  text: string;
  score: number;
  in_text: string[];
  in_path: string[];
  lines: { number: number; text: string; clues: string[] }[];
  by_meaning: boolean;
};

/** A model that is set up. If it is not local, it receives words from documents or code. */
export type ModelInUse = { provider: string; model: string; is_local: boolean };

export type Repositories = { items: Repository[]; meaning: ModelInUse | null; checker: ModelInUse | null };

/** What a person decided about one file. It holds as long as nothing changed since. */
export type FileLink = {
  file_id: string;
  path: string;
  state: "approved" | "rejected";
  decided_at: string;
  requirement_changed: boolean;
  file_changed: boolean;
  file_missing: boolean;
};

export type Links = { files: FileLink[]; can_link: boolean };

/** One row of a comparison, and the repository to look in. */
export type RowInCode = {
  old: string;
  new: string;
  old_places: number[];
  new_places: number[];
  repository: string;
};

/**
 * What a model said about one piece of a file. Only the evidence is a fact, because the server found
 * those words in that line. The three parts joined are the whole line.
 */
export type Finding = {
  impact: "likely" | "possible" | "none" | "uncertain";
  reason: "states_earlier_rule" | "misses_new_rule" | "still_correct" | "other_subject" | "not_enough_text";
  evidence: { line: number; before: string; text: string; after: string }[];
};

export type Affected = {
  repository: Repository;
  clues: string[];
  results: Found[];
  links: Links;
  meaning:
    | (ModelInUse & {
        used: boolean;
        problem: string | null;
        coverage: { pieces: number; prepared: number; left_out: number };
      })
    | null;
  findings: Record<string, Finding>;
  checks_left: number | null;
};

export type Excerpt = { before: string; text: string; after: string; first_line: number };

export type Result = {
  system: string;
  role: "baseline" | "rules" | "ai";
  value: number;
  counts: string;
  mistakes: string | null;
};

export type Measurement = {
  id: string;
  title: string;
  measure: string;
  target: number | null;
  cases: string;
  results: Result[];
  note: string | null;
};

/** Amounts of money are text, so that no digit is lost. */
export type Metrics = {
  documents: number;
  versions: number;
  requirements: number;
  model: ModelInUse | null;
  search_model: ModelInUse | null;
  check_model: ModelInUse | null;
  monthly_limit_usd: string | null;
  spent_this_month_usd: string;
  usage: {
    provider: string;
    model: string;
    calls: number;
    answered: number;
    input_tokens: number;
    output_tokens: number;
    cost_usd: string;
    median_ms: number | null;
    slowest_ms: number | null;
  }[];
  quality: {
    model_measured_on: string;
    limits: string;
    measurements: Measurement[];
    model_speed: {
      model: string;
      calls: number;
      dollars_per_call: number;
      median_seconds: number;
    };
    not_measured: { title: string; target: string; reason: string }[];
  };
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export async function call<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, options);
  } catch (error) {
    if (options?.signal?.aborted) throw error;
    throw new ApiError("The SpecDiff server did not answer. Check that it is running.", 0);
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body && typeof body === "object" && "detail" in body ? body.detail : null;
    const message =
      typeof detail === "string"
        ? detail
        : response.status === 422
          ? "The server did not accept these values."
          : "The SpecDiff server could not complete this. Check that it is running.";
    throw new ApiError(message, response.status);
  }
  return body as T;
}

/** Options for `call` that send a value. */
export function sending(value: unknown): RequestInit {
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(value),
  };
}

export function createSource(name: string): Promise<{ id: string }> {
  return call("/sources", sending({ name }));
}

export function decideLink(
  sourceId: string,
  row: RowInCode,
  file: string,
  state: "approved" | "rejected" | "withdrawn",
): Promise<Links> {
  return call(`/sources/${sourceId}/links`, sending({ ...row, file, state }));
}

/** Ask the model about one change. This can cost money. */
export function askModel(
  sourceId: string,
  question: { old: string; new: string; old_position: number; new_position: number },
): Promise<Judgement> {
  return call(`/sources/${sourceId}/judgements`, sending(question));
}

/** Ask the model whether one piece of a file needs work. This can cost money. */
export function checkPiece(sourceId: string, row: RowInCode, piece: string): Promise<Finding> {
  return call(`/sources/${sourceId}/findings`, sending({ ...row, piece }));
}

export async function uploadVersion(sourceId: string, file: File): Promise<string> {
  const { id } = await sendFile<{ id: string }>(`/sources/${sourceId}/versions`, file);
  return id;
}

/** Ask which stored document this file replaces. The server does not keep the file. */
export function recognize(file: File): Promise<Recognized> {
  return sendFile("/recognitions", file);
}

async function sendFile<T>(path: string, file: File): Promise<T> {
  const limit = FILE_LIMITS[/\.[^.]*$/.exec(file.name.toLowerCase())?.[0] ?? ""];
  if (limit && file.size > limit) {
    const size = limit < 1_000_000 ? `${limit / 1000} KB` : `${limit / 1_000_000} MB`;
    throw new ApiError(`“${file.name}” is larger than ${size}.`, 413);
  }
  try {
    return await call<T>(`${path}?${new URLSearchParams({ filename: file.name })}`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    });
  } catch (error) {
    if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
      throw new ApiError(`“${file.name}” was not stored. ${error.message}`, error.status);
    }
    throw error;
  }
}

/** Where the browser can download the original file. */
export function fileAddress(versionId: string): string {
  return `/api/versions/${versionId}/file`;
}

export function messageOf(error: unknown): string {
  return error instanceof ApiError ? error.message : "Something went wrong. Try again.";
}
