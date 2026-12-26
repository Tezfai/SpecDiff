"use client";

import { useCallback, useEffect, useState } from "react";

import { call, messageOf, sending } from "./api";

type Result<T> = { key: string; path: string; data?: T; error?: string };

export type Loaded<T> = {
  data: T | undefined;
  error: string | undefined;
  reload: () => void;
};

/**
 * Load a path. A null path loads nothing. Both `data` and `error` are undefined while loading.
 * With `keep`, the old data stays while the same path is loaded again. With `body`, the value is sent
 * with POST.
 */
export function useApi<T>(path: string | null, options?: { keep?: boolean; body?: unknown }): Loaded<T> {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<Result<T> | null>(null);
  const body = options?.body === undefined ? null : JSON.stringify(options.body);
  const key = `${attempt} ${path} ${body}`;

  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    const request = body === null ? {} : sending(JSON.parse(body));
    call<T>(path, { ...request, signal: controller.signal }).then(
      (data) => setResult({ key, path, data }),
      (error: unknown) => {
        if (!controller.signal.aborted) setResult({ key, path, error: messageOf(error) });
      },
    );
    return () => controller.abort();
  }, [key, path, body]);

  // An answer to an earlier path is never shown for the current one.
  const isKept = options?.keep && result?.path === path && result?.data !== undefined;
  const current = result?.key === key || isKept ? result : null;
  const reload = useCallback(() => setAttempt((value) => value + 1), []);
  return { data: current?.data, error: current?.error, reload };
}
