"use client";

import { signOut } from "@/lib/api";
import { visible } from "@/lib/text";
import { useAction } from "@/lib/use-action";

import { useMe } from "./session";

/** Who is signed in. Nothing on a computer without sign-in. */
export function Account() {
  const me = useMe();
  const { busy, problem, run } = useAction();
  if (!me?.name) return null;
  const leave = () =>
    run(async () => {
      await signOut();
      // A new page, so that nothing that was loaded stays in this one.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/");
    });
  return (
    <div className="account">
      <span className="quiet">{problem ?? visible(me.name)}</span>
      <button type="button" className="small" aria-disabled={busy} onClick={leave}>
        Sign out
      </button>
    </div>
  );
}
