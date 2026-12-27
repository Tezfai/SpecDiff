"use client";

import { createContext, type ReactNode, useContext, useEffect, useState } from "react";

import { SIGNED_OUT } from "@/lib/api";
import type { Me } from "@/lib/types";
import { type Loaded, useApi } from "@/lib/use-api";

import { Failure } from "./failure";
import { SignIn } from "./sign-in";

const Session = createContext<{ me: Loaded<Me>; isSignedOut: boolean } | null>(null);

/** Knows who uses SpecDiff, for the whole page. */
export function SessionProvider({ children }: { children: ReactNode }) {
  const me = useApi<Me>("/me", { keep: true });
  const [isSignedOut, setSignedOut] = useState(false);
  useEffect(() => {
    const leave = () => setSignedOut(true);
    window.addEventListener(SIGNED_OUT, leave);
    return () => window.removeEventListener(SIGNED_OUT, leave);
  }, []);
  return <Session value={{ me, isSignedOut }}>{children}</Session>;
}

function useSession() {
  const session = useContext(Session);
  if (!session) throw new Error("SessionProvider is missing");
  return session;
}

/** Undefined while that is not known, or if nobody is signed in. */
export function useMe(): Me | undefined {
  const { me, isSignedOut } = useSession();
  return isSignedOut ? undefined : me.data;
}

/** Whether to show buttons that change something. The server decides again about each request. */
export function useMayEdit(): boolean {
  const me = useMe();
  return me !== undefined && me.role !== "viewer";
}

/** Shows the page only to people who may see it. */
export function Gate({ children }: { children: ReactNode }) {
  const { me, isSignedOut } = useSession();
  if (isSignedOut) return <SignIn />;
  if (me.data) return children;
  return (
    <div className="page">
      {me.error ? <Failure message={me.error} retry={me.reload} /> : <p role="status">Loading…</p>}
    </div>
  );
}
