/** Calls to the API of the backend, `backend/src/specdiff/api/`. */

import type { Checks, Finding, Judgement, Kind, Links, Member, PlacesInCode, Recognized, Review, Role, RowInCode } from "./types";

/** Kinds of file that can be uploaded. Word and PDF files are packed and can hold pictures. */
export const FILE_LIMITS: Record<string, number> = {
  ".docx": 10_000_000,
  ".pdf": 10_000_000,
  ".md": 500_000,
  ".markdown": 500_000,
  ".txt": 500_000,
};

/** Sent to the window when the server does not know this person (any more). */
export const SIGNED_OUT = "specdiff-signed-out";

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
    if (response.status === 401) window.dispatchEvent(new Event(SIGNED_OUT));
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
export function sending(value: unknown, method = "POST"): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(value),
  };
}

export function createSource(name: string): Promise<{ id: string }> {
  return call("/sources", sending({ name }));
}

export function renameSource(id: string, name: string): Promise<void> {
  return call(`/sources/${encodeURIComponent(id)}`, sending({ name }, "PATCH"));
}

/** Put a document into a folder. An empty one takes it out. */
export function moveSource(id: string, folder: string): Promise<void> {
  return call(`/sources/${encodeURIComponent(id)}`, sending({ folder }, "PATCH"));
}

/** Remove a document for good. `name` is what the person typed, and the server compares it. */
export function removeSource(id: string, name: string): Promise<void> {
  return call(`/sources/${encodeURIComponent(id)}/removal`, sending({ name }));
}

export function signOut(): Promise<void> {
  return call("/sign-out", { method: "POST" });
}

export function invite(name: string, role: Role): Promise<Member[]> {
  return call("/people", sending({ name, role }));
}

/** Null removes the person. */
export function setRole(id: string, role: Role | null): Promise<Member[]> {
  return call(`/people/${encodeURIComponent(id)}`, sending({ role }));
}

/** Follow a public repository on GitHub. Its files are loaded later, in the background. */
export function followRepository(name: string): Promise<{ id: string }> {
  return call("/repositories", sending({ name }));
}

export function lookForCommits(id: string): Promise<{ id: string }> {
  return call(`/repositories/${encodeURIComponent(id)}/look`, { method: "POST" });
}

export function decideLink(
  sourceId: string,
  row: RowInCode,
  file: string,
  state: "approved" | "rejected" | "withdrawn",
  kind: Kind | null = null,
): Promise<Links> {
  return call(`/sources/${sourceId}/links`, sending({ ...row, file, state, kind }));
}

/** Save a decision about one place. Returns all decisions for this change. */
export function reviewPlace(
  sourceId: string,
  row: RowInCode,
  piece: string,
  verdict: Review["verdict"] | "withdrawn",
): Promise<Review[]> {
  return call(`/sources/${sourceId}/reviews`, sending({ ...row, piece, verdict }));
}

/** Agree to exactly this text. SpecDiff then creates the issue on GitHub in the background, once. */
export function approveIssue(
  sourceId: string,
  row: RowInCode,
  text: { title: string; body: string; evidence: string },
): Promise<null> {
  return call(`/sources/${sourceId}/issues`, sending({ ...row, ...text }));
}

/** Ask the model about one change. This can cost money. */
export function askModel(
  sourceId: string,
  question: { old: string; new: string; old_place: number; new_place: number },
): Promise<Judgement> {
  return call(`/sources/${sourceId}/judgements`, sending(question));
}

/** Ask the model whether one piece of a file needs work. This can cost money. */
export function checkPiece(sourceId: string, row: RowInCode, piece: string): Promise<Finding> {
  return call(`/sources/${sourceId}/findings`, sending({ ...row, piece }));
}

/**
 * What the model said about many places. "start" asks about all without an answer, which can cost
 * money, and "stop" takes back what was not asked yet. Neither waits for the model.
 */
export function checkPlaces(
  sourceId: string,
  places: PlacesInCode,
  action: "" | "start" | "stop",
  signal?: AbortSignal,
): Promise<Checks> {
  return call(`/sources/${sourceId}/checks${action && `/${action}`}`, { ...sending(places), signal });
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
