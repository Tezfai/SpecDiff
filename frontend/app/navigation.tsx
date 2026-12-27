"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { useMe } from "./session";

export function Navigation() {
  const path = usePathname();
  const me = useMe();
  if (!me) return null;
  const isDocument = path.startsWith("/documents") || path.startsWith("/compare");
  return (
    <nav aria-label="Main">
      <Link href="/" aria-current={path === "/" ? "page" : isDocument ? "true" : undefined}>
        Documents
      </Link>
      <Link href="/repositories" aria-current={path === "/repositories" ? "page" : undefined}>
        Repositories
      </Link>
      <Link href="/metrics" aria-current={path === "/metrics" ? "page" : undefined}>
        Metrics
      </Link>
      {me.name && me.role === "admin" && (
        <Link href="/people" aria-current={path === "/people" ? "page" : undefined}>
          People
        </Link>
      )}
    </nav>
  );
}
