import { test } from "node:test";
import assert from "node:assert/strict";

test("tabs keep independent selections and media links carry the selected profile", async (t) => {
  const storage = () => {
    const values = new Map();
    return { getItem: key => values.get(key), setItem: (key, value) => values.set(key, value) };
  };
  const shared = storage();
  const tab = () => ({ localStorage: shared, sessionStorage: storage(), dispatchEvent() {} });
  const sports = tab(), gaming = tab();
  t.after(() => { delete globalThis.window; });
  const path = "../src/lib/profile-store.ts";
  globalThis.window = sports;
  (await import(path + "?a")).setActiveProfileSlug("Sports");
  globalThis.window = gaming;
  (await import(path + "?b")).setActiveProfileSlug("gaming");
  assert.equal((await import(path + "?bReload")).getActiveProfileSlug(), "gaming");
  globalThis.window = sports;
  const a = await import(path + "?aReload");
  assert.equal(a.getActiveProfileSlug(), "sports");
  assert.equal(a.profileUrl("/clips/a?x=1#preview"), "/clips/a?x=1&profile=sports#preview");
  assert.equal(a.profileUrl("http://localhost:8000/file?profile=default"),
               "http://localhost:8000/file?profile=sports");
});
