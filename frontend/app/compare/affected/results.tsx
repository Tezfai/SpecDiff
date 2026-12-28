"use client";

import { useMemo, useRef, useState } from "react";

import { checkPiece, decideLink, reviewPlace } from "@/lib/api";
import { count, visible } from "@/lib/text";
import type { Affected, Issues, Kind, Links, ModelInUse, Repository, Review, RowInCode } from "@/lib/types";
import { useAction } from "@/lib/use-action";
import { useApi } from "@/lib/use-api";

import { Failure } from "../../failure";
import { useMayEdit } from "../../session";
import { AskAll } from "./ask-all";
import { changeSince, Decide, doing, EarlierReviews, FileList, holds, KindChoice } from "./decisions";
import { IssuePanel } from "./issue";
import { Place } from "./place";
import { useChecks } from "./use-checks";

const SHOWN = 10;

type State = "approved" | "rejected" | "withdrawn";

const SAID: Record<State, string> = {
  approved: "linked to this requirement",
  rejected: "marked as not related",
  withdrawn: "your decision was removed",
};

/** What one change may affect, and what a person decided about it. */
export function Results(props: {
  sourceId: string;
  change: RowInCode;
  repository: Repository;
  checker: ModelInUse | null;
}) {
  const { sourceId, change, repository, checker } = props;
  const [all, setAll] = useState(false);
  const [saved, setSaved] = useState<{ links: Links; message: string } | null>(null);
  const [reviewed, setReviewed] = useState<Review[] | null>(null);
  const { busy, problem, run } = useAction();
  const mayEdit = useMayEdit();
  const top = useRef<HTMLParagraphElement>(null);
  const { data, error, reload } = useApi<Affected>(`/sources/${sourceId}/affected`, { body: change, keep: true });
  const issues = useApi<Issues>(`/sources/${sourceId}/issues/draft`, { body: change, keep: true });
  const places = useMemo(
    () => ({ ...change, pieces: data?.results.map((item) => item.chunk_id) ?? [] }),
    [change, data],
  );
  const { checks, unreachable, send, add } = useChecks(sourceId, places, data?.checks ?? null, reload);

  if (error) return <Failure message={error} retry={reload} />;
  if (!data) return <p role="status">Searching {visible(repository.name)}…</p>;

  const links = saved?.links ?? data.links;
  const linked = links.files.filter((link) => link.state === "approved");
  const unrelated = links.files.filter((link) => link.state === "rejected" && holds(link));
  const results = data.results.filter((item) => !unrelated.some((link) => link.file_id === item.file_id));
  const more = results.length - SHOWN;
  const reviews = reviewed ?? data.reviews;
  const isShown = (review: Review) => results.some((item) => item.chunk_id === review.chunk_id);
  const earlier = reviews.filter((review) => !isShown(review));
  const decided = reviews.filter(isShown);
  const needWork = decided.filter((review) => review.verdict === "needs_work").length;

  const review = async (piece: string, verdict: Review["verdict"] | "withdrawn") => {
    setReviewed(await reviewPlace(sourceId, change, piece, verdict));
    issues.reload(); // The text of an issue is about these decisions.
  };

  const undo = (item: Review) =>
    run(async () => {
      await review(item.chunk_id, "withdrawn");
      top.current?.focus();
    });

  const decide = (
    file: { file_id: string; path: string },
    state: State,
    { isGone = false, kind = null }: { isGone?: boolean; kind?: Kind | null } = {},
  ) =>
    run(async () => {
      setSaved((before) => before && { ...before, message: "" });
      const answer = await decideLink(sourceId, change, file.file_id, state, kind);
      setSaved({ links: answer, message: `${visible(file.path)}: ${kind ? doing(kind) : SAID[state]}.` });
      // The pressed button disappears, so the keyboard continues from the message.
      if (isGone) top.current?.focus();
      if (state === "withdrawn") reload(); // Places of a hidden file were not in the first answer.
    });

  return (
    <section className="affected" aria-label="Code that may be affected">
      <p role="status" ref={top} tabIndex={-1}>
        {saved?.message && <span className="saved">{saved.message} </span>}
        {results.length === 0 ? (
          <>
            Nothing {unrelated.length > 0 && "else "}in {visible(repository.name)} looks related. This does not prove
            that nothing is affected.
          </>
        ) : (
          <>
            <strong>{count(results.length, "place")} to check</strong>, the closest first. These share words
            {data.meaning?.used ? ", amounts or meaning" : " or amounts"} with the requirement. Some will not be
            affected, and some affected places can be missing.
          </>
        )}
      </p>
      {decided.length > 0 && (
        <p>
          Decided: {decided.length} of {results.length}. Needs work: {needWork}. Not affected:{" "}
          {decided.length - needWork}.
        </p>
      )}
      {problem && (
        <p className="notice error" role="alert">
          Not saved: {problem}
        </p>
      )}
      <p className="quiet">
        {data.clues.length > 0 && <>Looked for: {data.clues.map(visible).join(", ")}. </>}
        {data.meaning && <MeaningNote meaning={data.meaning} />}
      </p>
      {!links.can_link && (
        <p className="quiet">
          Files cannot be linked to this text, because it is not a requirement. A requirement has a word such as “shall”
          or “must”.
        </p>
      )}
      {linked.length > 0 && (
        <FileList title="Linked files" files={linked}>
          {(link) => (
            <>
              {holds(link) && (
                <KindChoice link={link} busy={busy} onChoose={(kind) => decide(link, "approved", { kind })} />
              )}
              {!holds(link) && !link.file_missing && (
                <Decide
                  label="Still related"
                  about={visible(link.path)}
                  busy={busy}
                  onPress={() => decide(link, "approved", { isGone: true, kind: link.kind })}
                />
              )}
              <Decide
                label="Remove link"
                about={visible(link.path)}
                busy={busy}
                onPress={() => decide(link, "withdrawn", { isGone: true })}
              />
            </>
          )}
        </FileList>
      )}
      <IssuePanel sourceId={sourceId} change={change} repository={repository.name} loaded={issues} />
      {earlier.length > 0 && <EarlierReviews reviews={earlier} busy={busy} onRemove={undo} />}
      {checks && checker && mayEdit && results.length > 1 && (
        <AskAll
          checks={checks}
          pieces={results.map((item) => item.chunk_id)}
          checker={checker}
          unreachable={unreachable}
          onSend={send}
        />
      )}
      <ol>
        {results.slice(0, all ? undefined : SHOWN).map((item) => {
          const link = links.files.find((other) => other.file_id === item.file_id);
          const decision = reviews.find((other) => other.chunk_id === item.chunk_id);
          const isLinked = link?.state === "approved" && holds(link);
          return (
            <Place
              key={item.chunk_id}
              item={item}
              note={link?.state === "rejected" ? `Marked as not related before. ${changeSince(link)}` : null}
              finding={checks?.findings[item.chunk_id] ?? null}
              isWaiting={checks?.waiting.includes(item.chunk_id) ?? false}
              unanswered={checks?.problems[item.chunk_id] ?? null}
              isTest={checker?.is_local ?? false}
              verdict={decision?.verdict ?? null}
              decidedBy={decision?.decided_by ?? null}
              onReview={(verdict) => review(item.chunk_id, verdict)}
              onAsk={
                checker && mayEdit
                  ? async () => add(item.chunk_id, await checkPiece(sourceId, change, item.chunk_id))
                  : null
              }
            >
              {links.can_link && mayEdit && (
                <div className="decisions" role="group" aria-label={`Whether ${visible(item.path)} belongs to this requirement`}>
                  <span className="quiet">This file:</span>
                  <Decide
                    label={isLinked ? "Remove link" : "Related"}
                    about={visible(item.path)}
                    busy={busy}
                    onPress={() => decide(item, isLinked ? "withdrawn" : "approved")}
                  />
                  <Decide
                    label="Not related"
                    about={visible(item.path)}
                    busy={busy}
                    onPress={() => decide(item, "rejected", { isGone: true })}
                  />
                </div>
              )}
            </Place>
          );
        })}
      </ol>
      {more > 0 && !all && (
        <button type="button" onClick={() => setAll(true)}>
          Show {more} more, less close
        </button>
      )}
      {unrelated.length > 0 && (
        <details>
          <summary>{count(unrelated.length, "file")} marked as not related</summary>
          <FileList files={unrelated}>
            {(link) => (
              <Decide
                label="Search again"
                about={visible(link.path)}
                busy={busy}
                onPress={() => decide(link, "withdrawn", { isGone: true })}
              />
            )}
          </FileList>
        </details>
      )}
    </section>
  );
}

function MeaningNote({ meaning }: { meaning: NonNullable<Affected["meaning"]> }) {
  const { coverage } = meaning;
  const missing = coverage.pieces - coverage.prepared - coverage.left_out;
  const model = meaning.provider === "simulated" ? "a simulated model, which only counts words" : meaning.model;
  return (
    <>
      {meaning.used ? <>Also searched by meaning, with {model}. </> : <>Only words were searched. {meaning.problem} </>}
      {missing > 0 && (
        <>
          {count(missing, "piece")} of {coverage.pieces.toLocaleString("en")} must still be prepared with{" "}
          <code className="command">scripts/prepare_search.py</code>.{" "}
        </>
      )}
      {coverage.left_out > 0 && (
        <>
          {count(coverage.left_out, "piece")} may hold a password or key, so no model received{" "}
          {coverage.left_out === 1 ? "it" : "them"}.
        </>
      )}
    </>
  );
}
