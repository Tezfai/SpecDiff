import type { Metadata, Viewport } from "next";
import Link from "next/link";
import { connection } from "next/server";

import { Account } from "./account";
import "./globals.css";
import { Navigation } from "./navigation";
import { Gate, SessionProvider } from "./session";

export const metadata: Metadata = {
  title: { default: "SpecDiff", template: "%s · SpecDiff" },
  description: "Keep your requirements and policies, and see what each new version changes.",
};

export const viewport: Viewport = { colorScheme: "light dark" };

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // Pages are made for each request, because the scripts in them need its word. See proxy.ts.
  await connection();
  return (
    <html lang="en">
      <body>
        <a className="skip" href="#main">
          Skip to content
        </a>
        <SessionProvider>
          <header className="bar">
            <Link href="/" className="brand">
              {/* One line before and one after: the two colors that mark old and new everywhere. */}
              <svg viewBox="0 0 20 20" aria-hidden="true">
                <rect className="mark-old" x="1" y="4" width="12" height="5" rx="2.5" />
                <rect className="mark-new" x="7" y="11" width="12" height="5" rx="2.5" />
              </svg>
              SpecDiff
            </Link>
            <Navigation />
            <Account />
          </header>
          <main id="main" tabIndex={-1}>
            <Gate>{children}</Gate>
          </main>
        </SessionProvider>
      </body>
    </html>
  );
}
