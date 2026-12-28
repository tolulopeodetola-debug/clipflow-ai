import test from "node:test";
import assert from "node:assert/strict";
import { canDownload } from "../src/components/clips/download-policy.ts";
import { formatBytes, formatDuration, formatStatus } from "../src/utils/format.ts";

const clip = { clip_id: "a", review_status: "approved" };
const ready = { ...clip, scope: "content_readiness", ready: true, export_ready: true };
test("matching approved content can be downloaded", () => {
  assert.equal(canDownload(clip, ready, false), true);
});
for (const [name, response] of Object.entries({
  loading: undefined,
  stale: { ...ready, clip_id: "b" },
  blocked: { ...ready, export_ready: false },
  incomplete: { ...ready, ready: false },
  rejected: { ...ready, review_status: "rejected" },
  unrelated: { ...ready, scope: "internal_publishing_handoff" },
})) {
  test("disable download when " + name, () => {
    assert.equal(canDownload(clip, response, false), false);
  });
}
test("errors and local review changes override cached readiness", () => {
  assert.equal(canDownload(clip, ready, true), false);
  assert.equal(canDownload({ ...clip, review_status: "pending_review" }, ready, false), false);
});
test("clip and job display values", () => {
  assert.equal(formatDuration(3599.8), "1h 0m 0s");
  assert.equal(formatDuration(-1), "0s");
  assert.equal(formatBytes(1500000), "1.50 MB");
  assert.equal(formatStatus("pending_review"), "Pending Review");
});
