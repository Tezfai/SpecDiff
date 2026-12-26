"use client";

/** Shown if a screen fails in a way that it did not expect itself. */
export default function ScreenError({ reset }: { reset: () => void }) {
  return (
    <div className="page">
      <h1>This page stopped working</h1>
      <div className="notice error" role="alert">
        <p>Your stored documents and decisions are not affected.</p>
        <button type="button" onClick={reset}>
          Try again
        </button>
      </div>
    </div>
  );
}
