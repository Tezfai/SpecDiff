"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, checkPlaces, messageOf } from "@/lib/api";
import type { Checks, Finding, PlacesInCode } from "@/lib/types";

const LOOK_EVERY = 1500; // Milliseconds.
const LOOK_AFTER_FAILURE = 5000;

/**
 * What the AI said about places, kept up to date while questions wait on the server. `first` came
 * with the search. After another search, everything that is newer than the old one is forgotten.
 */
export function useChecks(sourceId: string, places: PlacesInCode, first: Checks | null, onGone: () => void) {
  const [newer, setNewer] = useState<{ first: Checks | null; checks: Checks } | null>(null);
  const [failure, setFailure] = useState<{ attempt: number; message: string } | null>(null);
  const checks = newer?.first === first ? newer.checks : first;
  const isWaiting = checks !== null && checks.waiting.length > 0;
  const body = JSON.stringify(places);

  useEffect(() => {
    if (!isWaiting) return;
    const controller = new AbortController();
    const timer = setTimeout(
      () =>
        checkPlaces(sourceId, JSON.parse(body), "", controller.signal).then(
          (answer) => {
            setFailure(null);
            setNewer({ first, checks: answer });
          },
          (error: unknown) => {
            if (controller.signal.aborted) return;
            // The code got a new commit since, so these places must be searched again.
            if (error instanceof ApiError && error.status === 404) onGone();
            setFailure((before) => ({ attempt: (before?.attempt ?? 0) + 1, message: messageOf(error) }));
          },
        ),
      failure ? LOOK_AFTER_FAILURE : LOOK_EVERY,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [isWaiting, checks, failure, sourceId, body, first, onGone]);

  const send = useCallback(
    async (action: "start" | "stop") =>
      setNewer({ first, checks: await checkPlaces(sourceId, JSON.parse(body), action) }),
    [sourceId, body, first],
  );

  /** Add one answer that did not come from here. */
  const add = useCallback(
    (piece: string, finding: Finding) =>
      setNewer((before) => {
        const known = before?.first === first ? before.checks : first;
        return known && { first, checks: { ...known, findings: { ...known.findings, [piece]: finding } } };
      }),
    [first],
  );

  return { checks, unreachable: isWaiting ? (failure?.message ?? null) : null, send, add };
}
