import { type NextRequest, NextResponse } from "next/server";

const POLICY = "Content-Security-Policy";

/**
 * Tell the browser what a page may load, so that a script that got into one from a document cannot
 * run, and nothing can be sent to another website. Next.js reads the word from the request and puts
 * it on its own scripts.
 */
export function proxy(request: NextRequest): NextResponse {
  const word = Buffer.from(crypto.randomUUID()).toString("base64");
  const isDevelopment = process.env.NODE_ENV === "development";
  const policy = [
    "default-src 'self'",
    // React needs eval for its messages while developing, but not in the built screens.
    `script-src 'self' 'nonce-${word}' 'strict-dynamic'${isDevelopment ? " 'unsafe-eval'" : ""}`,
    // The bars in the metrics are sized in the page itself.
    "style-src 'self' 'unsafe-inline'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "object-src 'none'",
  ].join("; ");
  const headers = new Headers(request.headers);
  headers.set(POLICY, policy);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set(POLICY, policy);
  return response;
}

// Pages only. The API answers with data, and the files of the build are the same for everyone.
export const config = { matcher: ["/((?!api/|_next/static|_next/image).*)"] };
