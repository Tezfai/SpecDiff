import next from "eslint-config-next/core-web-vitals";
import typescript from "eslint-config-next/typescript";

const config = [
  { ignores: [".next/", "next-env.d.ts"] },
  ...next,
  ...typescript,
  // Documents are untrusted. Always render them as text.
  { rules: { "react/no-danger": "error" } },
];

export default config;
