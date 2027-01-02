/** What the API sends. Keep it equal to the models in `backend/src/specdiff/api/`. */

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
  folder: string | null;
  version_count: number;
  updated_at: string;
  current: Version | null;
};

export type Source = { id: string; name: string; folder: string | null; versions: Version[] };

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

export type Copy = { source_id: string; name: string; version_id: string; is_current: boolean };

export type Recognized = {
  decision: "match" | "unsure" | "new";
  suggestions: Suggestion[];
  copies: Copy[]; // Stored versions that are exactly this file.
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
  | "version"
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
  kind: "amount" | "strength" | "negation" | "condition" | "exception" | "item" | "detail" | "term" | "obligation";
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
    | "unread_content"
    | "scanned_page"
    | "scanned_text";
  line: number;
};

export type Format = "markdown" | "text" | "word" | "pdf";

export type ComparedVersion = {
  id: string;
  filename: string | null;
  source_format: Format;
  /** The first line of each page of a PDF file. Empty for others. */
  pages: number[];
  issues: Issue[];
};

export type Model = { provider: string; model: string; calls_left: number; highest_cost_usd: string };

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
  seen_at: string; // When this commit was last seen to be the newest.
  file_count: number;
  skipped_count: number;
};

/** What someone may do. A viewer only looks, a reviewer also decides, an admin also invites. */
export type Role = "viewer" | "reviewer" | "admin";

/** Who uses SpecDiff now. Without sign-in there is no name, and everything is allowed. */
export type Me = { id: string | null; name: string | null; role: Role };

export type Member = { id: string; name: string; role: Role; since: string };

/** A repository on GitHub. It is missing in `items` until its first commit was loaded. */
export type Followed = {
  id: string;
  name: string;
  address: string;
  is_private: boolean;
  is_waiting: boolean; // SpecDiff is looking for new commits, or will soon.
  is_overdue: boolean; // It waits, but nothing takes it.
  problem: string | null; // Why the last look did not work, or why it takes longer.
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

export type Repositories = {
  items: Repository[];
  followed: Followed[];
  can_add_private: boolean; // Whether this person can add private repositories from GitHub.
  meaning: ModelInUse | null;
  checker: ModelInUse | null;
};

/** What a file does for a requirement. */
export type Kind = "implements" | "tests" | "documents" | "configures";

/** What a person decided about one file. It holds as long as nothing changed since. */
export type FileLink = {
  file_id: string;
  path: string;
  state: "approved" | "rejected";
  kind: Kind | null; // What a person said.
  suggested_kind: Kind | null; // What the path looks like. A guess.
  decided_at: string;
  decided_by: string | null; // None if nobody had to sign in.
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

/** Places of one search, by piece. */
export type PlacesInCode = RowInCode & { pieces: string[] };

/** What the model said about places, and what is still open. Amounts of money are text. */
export type Checks = {
  findings: Record<string, Finding>;
  waiting: string[]; // The server asks about these by itself.
  problems: Record<string, string>; // Why there is no answer.
  note: string | null; // Why it takes longer.
  left: number; // Questions that this comparison may still use.
  highest_cost_usd: string; // Asking about the others never costs more.
  may_stop_early: boolean; // The limit for one run is lower than what the others could cost.
};

/** What a person decided about one place, for this change only. */
export type Review = {
  chunk_id: string;
  path: string;
  line_start: number;
  line_end: number;
  verdict: "needs_work" | "not_affected";
  decided_at: string;
  decided_by: string | null; // None if nobody had to sign in.
  file_changed: boolean;
};

/** A text for an issue, written from the decisions about places. Nothing is sent before an approval. */
export type Draft = {
  title: string;
  body: string;
  evidence: string; // Names the decisions that this text is about.
  is_fixed: boolean; // GitHub may have it already, so it can only be approved as it is.
};

export type IssueOnGitHub = {
  id: string;
  evidence: string;
  title: string;
  approved_by: string;
  approved_at: string;
  state: "waiting" | "created" | "failed";
  number: number | null;
  address: string | null;
  is_overdue: boolean; // It waits, but nothing takes it.
  problem: string | null;
};

export type Issues = {
  draft: Draft | null; // Null if nobody decided that a place needs work.
  left_out: number; // Places that need work, but whose file changed since the decision.
  can_create: boolean;
  is_public: boolean; // Whether everyone could read the issue.
  hint: string | null; // Why SpecDiff cannot create it.
  issues: IssueOnGitHub[];
};

export type Affected = {
  repository: Repository;
  clues: string[];
  results: Found[];
  links: Links;
  reviews: Review[];
  meaning:
    | (ModelInUse & {
        used: boolean;
        problem: string | null;
        coverage: { pieces: number; prepared: number; left_out: number };
      })
    | null;
  checks: Checks | null; // None without a model.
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

/** One way to find what a change affects. Shares are between 0 and 1. */
export type SearchMethod = {
  system: string;
  role: Result["role"];
  found_5: number;
  found_10: number;
  found_20: number;
  useful: number;
  first_right: number;
  milliseconds: number;
  highest_dollars: number;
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
    unsure: number;
    input_tokens: number;
    output_tokens: number;
    cost_usd: string;
    median_ms: number | null;
    slowest_ms: number | null;
  }[];
  agreement: { agreed: number; decided: number };
  activity: {
    needs_work: number;
    not_affected: number;
    related: number;
    not_related: number;
    issues_approved: number;
    issues_created: number;
  };
  jobs: {
    waiting: number;
    running: number;
    failed: number;
    succeeded: number;
    repeated: number;
    oldest_seconds: number | null;
  };
  quality: {
    model_measured_on: string;
    limits: string;
    measurements: Measurement[];
    search_methods: { cases: string; methods: SearchMethod[]; note: string };
    model_speed: {
      model: string;
      calls: number;
      dollars_per_call: number;
      median_seconds: number;
    };
    not_measured: { title: string; target: string; reason: string }[];
  };
};
