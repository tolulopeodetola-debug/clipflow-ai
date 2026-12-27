import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

// Both bundlers can finish successfully while shipping uncompiled Tailwind.
const directory = ".next/static";
const css = readdirSync(directory, { recursive: true })
  .filter(file => file.endsWith(".css"))
  .map(file => readFileSync(join(directory, file), "utf8"))
  .join("\n");

assert.doesNotMatch(css, /@(apply|tailwind|theme)\b/);
for (const rule of [
  /\.flex\s*\{\s*display:\s*flex\b/,
  /\.hidden\s*\{\s*display:\s*none\b/,
  /\.lg\\:block\s*\{\s*display:\s*block\b/,
  /\.lg\\:pl-64\s*\{\s*padding-left:/,
]) {
  assert.ok(rule.test(css), `Missing compiled ClipFlow layout rule ${rule}`);
}
console.log("Verified compiled dashboard and responsive sidebar CSS.");
