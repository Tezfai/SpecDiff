"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, askModel, messageOf } from "@/lib/api";
import type { Judgement } from "@/lib/types";

export type Question = Parameters<typeof askModel>[1];

const AT_ONCE = 3;

/**
 * Ask about many changes, a few at a time, until all are answered, someone stops it, the page is left
 * or something fails. Each answer is stored by the server, so nothing is asked or paid for twice.
 */
export function useAskAll(props: {
  sourceId: string;
  onAnswer: (place: number, answer: Judgement) => void;
  onLimit: () => void;
}) {
  const { sourceId, onAnswer, onLimit } = props;
  const stopped = useRef(true);
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(
    () => () => {
      stopped.current = true;
    },
    [],
  );

  const stop = useCallback(() => {
    stopped.current = true;
  }, []);

  const start = useCallback(
    async (questions: Question[]) => {
      if (!stopped.current) return;
      stopped.current = false;
      setAsking(true);
      setProblem(null);
      const waiting = [...questions];
      const work = async () => {
        for (let next = waiting.shift(); next && !stopped.current; next = waiting.shift()) {
          try {
            onAnswer(next.old_place, await askModel(sourceId, next));
          } catch (failure) {
            // Someone else is asking this one right now. Its own button stays.
            if (failure instanceof ApiError && failure.status === 409) continue;
            if (failure instanceof ApiError && failure.status === 429) onLimit();
            stopped.current = true;
            setProblem(messageOf(failure));
          }
        }
      };
      await Promise.all(Array.from({ length: AT_ONCE }, work));
      stopped.current = true;
      setAsking(false);
    },
    [sourceId, onAnswer, onLimit],
  );

  return { asking, problem, start, stop };
}
