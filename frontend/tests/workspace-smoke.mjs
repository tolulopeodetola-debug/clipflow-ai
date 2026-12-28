// Optional local Chrome check. Requires two playable pending clips with editable captions and playwright-core.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright-core");

async function checkWorkspace() {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const root = "http://127.0.0.1:3000/";
  const paths = ["", "profiles", "sources", "processing", "clips", "reviews", "panel",
    "discovery", "schedule", "autopilot", "accounts", "analytics", "settings"];
  try {
    const page = await browser.newPage({ serviceWorkers: "block" });
    const errors = [];
    page.on("pageerror", error => errors.push(error.name));
    page.on("response", response => {
      if (response.status() >= 400) errors.push(response.status());
    });
    await page.route("**/*", route => {
      const request = route.request();
      const url = new URL(request.url());
      if (!["127.0.0.1", "localhost"].includes(url.hostname)) return route.abort();
      if (request.method() === "POST" && url.pathname === "/api/v1/operations/activity") {
        return route.fulfill({ json: {} });
      }
      if (!["GET", "HEAD", "OPTIONS"].includes(request.method())) return route.abort();
      return route.continue();
    });

    for (const width of [1390, 375]) {
      await page.setViewportSize({ width, height: 850 });
      for (const path of paths) {
        await page.goto(root + path, { waitUntil: "domcontentloaded" });
        await page.locator("main h1").first().waitFor();
        await page.evaluate(() => document.fonts.ready);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, path);
        if (!path) {
          assert.equal(await page.locator('nav[aria-label="Workspace"] a:visible').count(), width === 375 ? 0 : 6);
          await page.locator("main a:has(video)").nth(1).click();
          await page.waitForURL("**/reviews?clip=*");
          const id = new URL(page.url()).searchParams.get("clip");
          await page.waitForFunction(id => {
            const video = document.querySelector("video[controls]");
            return video?.src.includes(id) && video.readyState >= 2;
          }, id);
          const approve = page.getByRole("button", {name:"Approve",exact:true});
          await approve.waitFor();
          const box = await approve.boundingBox();
          assert.ok(box && box.y >= 0 && box.y + box.height <= 850);
          if (width === 375) {
            await page.setViewportSize({width:844, height:390});
            const frame = await page.locator("video[controls]").first().boundingBox();
            const toolbar = await approve.boundingBox();
            assert.ok(frame && toolbar && frame.y + frame.height <= toolbar.y - 36, "Landscape controls overlap");
            await page.setViewportSize({width, height:850});
          }
          const timeline = page.getByText(/Caption timeline and framing/).first();
          const cue = page.getByLabel("Caption text");
          if (width === 375) {
            await timeline.click();
            const original = await cue.inputValue();
            const editor = page.getByRole("dialog",{name:"Clip editor"});
            await editor.getByRole("button",{name:"Zoom in"}).click();
            await editor.getByText("2×",{exact:true}).waitFor();
            await editor.getByRole("button",{name:"Zoom out"}).click();
            await editor.getByRole("slider",{name:"Trim start"}).press("ArrowRight");
            assert.equal(await editor.getByLabel("Trim start").inputValue(),"1");
            await cue.fill("Local draft");
            await page.getByRole("button", {name:"Undo",exact:true}).click();
            assert.equal(await cue.inputValue(), original);
            await page.getByRole("button", {name:"Redo",exact:true}).click();
            assert.equal(await cue.inputValue(), "Local draft");
            assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
            await editor.getByRole("button",{name:"Render new version"}).scrollIntoViewIfNeeded();
            const player=await editor.getByLabel("Edit preview").boundingBox();
            assert.ok(player && player.y>=0 && player.height>100 && player.y+player.height<=850);
            await page.keyboard.press("Escape");
            await editor.waitFor({state:"hidden"});
          }
          await page.locator("#review-reason").fill("Draft for local test");
          await page.getByRole("button", {name: "Next clip",exact:true}).click();
          await page.waitForFunction(id => {
            const video = document.querySelector("video[controls]");
            return video && !video.src.includes(id) && video.readyState >= 2;
          }, id);
          await page.waitForFunction(id => new URL(location.href).searchParams.get("clip") !== id, id);
          const next = page.url();
          await page.reload();
          await page.waitForFunction(id => document.querySelector("video[controls]")?.src.includes(id),
            new URL(next).searchParams.get("clip"));
          await page.getByRole("button", {name:"Previous",exact:true}).click();
          await page.waitForFunction(id => document.querySelector("video[controls]")?.src.includes(id), id);
          assert.equal(await page.locator("#review-reason").inputValue(), "Draft for local test");
          if (width === 375) {
            await timeline.click();
            assert.equal(await cue.inputValue(), "Local draft");
            assert.equal(await page.getByLabel("Trim start").inputValue(),"1");
            await page.getByRole("button",{name:"Close editor"}).click();
          }
          await page.locator("#review-reason").fill("");
          await page.locator("#review-reason").press("ArrowRight");
          assert.equal(new URL(page.url()).searchParams.get("clip"), id);
          const rights = page.getByRole("link", {name: /Review source rights/});
          if (await rights.count()) {
            await rights.click();
            await page.waitForURL("**/sources#rights-*");
            await page.waitForFunction(() => {
              const editor = document.querySelector(location.hash)?.querySelector("details[open] form");
              if (!editor) return false;
              const bounds = editor.getBoundingClientRect();
              return bounds.top < innerHeight && bounds.bottom > 0;
            });
          }
        }
      }
      console.log("Checked", paths.length, "routes and review navigation at", width, "px");
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}
checkWorkspace().catch(error => { console.error(error); process.exitCode = 1; });
