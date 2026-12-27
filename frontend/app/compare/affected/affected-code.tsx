"use client";

import { useId, useMemo, useState } from "react";

import type { Comparison, ModelInUse, Outcome, Repository, Row, RowInCode } from "@/lib/types";

import { Results } from "./results";

const OUTCOMES = new Set<Outcome>(["material", "unclear", "uncertain", "added", "removed", "split", "merge"]);

/** Whether the meaning may have changed, so that code may need work. A heading says too little. */
export function mayAffect(row: Row): boolean {
  return OUTCOMES.has(row.outcome) && [...row.old, ...row.new].every((item) => item.kind !== "heading");
}

export function AffectedCode(props: {
  sourceId: string;
  comparison: Comparison;
  row: Row;
  name: string;
  repository: Repository;
  checker: ModelInUse | null;
}) {
  const { sourceId, comparison, row, name, repository, checker } = props;
  const [open, setOpen] = useState(false);
  const id = useId();
  const label = open ? "Hide code" : "Find affected code";
  const change: RowInCode = useMemo(
    () => ({
      old: comparison.old.id,
      new: comparison.new.id,
      old_places: row.old.map((item) => item.place),
      new_places: row.new.map((item) => item.place),
      repository: repository.id,
    }),
    [comparison, row, repository],
  );
  return (
    <div className="detail">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        aria-label={`${label} for ${name}`}
        onClick={() => setOpen(!open)}
      >
        {label}
      </button>
      <div id={id} hidden={!open}>
        {open && <Results sourceId={sourceId} change={change} repository={repository} checker={checker} />}
      </div>
    </div>
  );
}
