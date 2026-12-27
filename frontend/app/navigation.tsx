"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

export function Navigation() {
  const path = usePathname();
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
    </nav>
  );
}
