import type { Metadata } from "next";

import { MetricsScreen } from "./metrics-screen";

export const metadata: Metadata = { title: "Metrics" };

export default function MetricsPage() {
  return <MetricsScreen />;
}
