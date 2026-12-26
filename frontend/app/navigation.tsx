"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

export function Navigation() {
  const path = usePathname();
  const isMetrics = path.startsWith("/metrics");
  return (
    <nav aria-label="Main">
      <Link href="/" aria-current={path === "/" ? "page" : isMetrics ? undefined : "true"}>
        Documents
      </Link>
      <Link href="/metrics" aria-current={isMetrics ? "page" : undefined}>
        Metrics
      </Link>
    </nav>
  );
}
