"use client";

import { useCallback, useRef, useState } from "react";

import { messageOf } from "./api";

export type Action = {
  busy: boolean;
  problem: string | null;
  /** Returns whether it worked. Never throws. */
  run: (action: () => Promise<void>) => Promise<boolean>;
};

/** Send something once: while it runs, pressing again does nothing. A failure becomes `problem`. */
export function useAction(): Action {
  const running = useRef(false); // Known at once, unlike state, so a double click sends one request.
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const run = useCallback(async (action: () => Promise<void>) => {
    if (running.current) return false;
    running.current = true;
    setBusy(true);
    setProblem(null);
    try {
      await action();
      return true;
    } catch (failure) {
      setProblem(messageOf(failure));
      return false;
    } finally {
      running.current = false;
      setBusy(false);
    }
  }, []);
  return { busy, problem, run };
}
