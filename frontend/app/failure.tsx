import Link from "next/link";

import type { Loaded } from "@/lib/use-api";

export function Failure({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="notice error" role="alert">
      <p>{message}</p>
      <button type="button" onClick={retry}>
        Try again
      </button>
    </div>
  );
}

/** Shown instead of a page about a document that could not be loaded. */
export function DocumentMissing({ source }: { source: Loaded<unknown> }) {
  return (
    <div className="page">
      <h1>{source.isMissing ? "No such document" : "Document not available"}</h1>
      {source.isMissing ? (
        <p>There is no document at this address. Part of the address may be missing.</p>
      ) : (
        <Failure message={source.error ?? ""} retry={source.reload} />
      )}
      <p>
        <Link href="/">Back to all documents</Link>
      </p>
    </div>
  );
}
