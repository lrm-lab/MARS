import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFile } from "node:fs/promises";

const { chromium } = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || "playwright");
const browser = await chromium.launch({ headless: true });
const assets = { "/": "hosted.html", "/coforge/portal.js": "hosted.js", "/coforge/portal.css": "hosted.css" };
const member = "30000000-0000-4000-8000-000000000001";
const group = { space: "10000000-0000-4000-8000-000000000002", name: "研发组",
  owner: true, role: "write", kind: "shared" };
const root = "/coforge/personal-spaces";
try {
  for (const width of [390, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 844 }, isMobile: width < 500 });
    page.setDefaultTimeout(5000);
    const writes = [];
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.route("**/*", async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      if (assets[path]) {
        const file = new URL("../web/" + assets[path], import.meta.url);
        return route.fulfill({ body: await readFile(file), contentType:
          path === "/" ? "text/html; charset=utf-8" : path.endsWith(".js") ? "text/javascript" : "text/css" });
      }
      if (path === "/coforge/session") return route.fulfill({ json: {
        user: { sub: "owner", workspace_id: "test-workspace" } } });
      if (path === root) return route.fulfill({ json: { items: [group] } });
      if (path === root + "/" + group.space + "/members" && req.method() === "POST") {
        writes.push(req.postDataJSON());
        return route.fulfill({ json: writes.at(-1) });
      }
      if (path.startsWith(root + "/" + group.space + "/")) return route.fulfill({ json: { items: [] } });
      return route.abort();
    });
    await page.goto("https://mars.test/");
    const form = page.locator("#share-space");
    const role = form.locator("select[name=role]");
    await role.selectOption("write");
    await form.locator("select[name=kind]").selectOption("app_agent");
    assert.equal(await role.inputValue(), "read");
    assert(await role.isDisabled());
    await form.locator("#member-input").fill(member);
    await form.locator("button").click();
    const remove = page.locator("#members button");
    await remove.waitFor();
    assert.match(await page.locator("#members").innerText(), /Agent · App 只读/);
    assert.equal(await page.locator("#members select").count(), 0);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth), 0);
    await remove.click();
    await remove.waitFor({ state: "detached" });
    assert.deepEqual(writes, ["read", null].map(role => ({ kind: "app_agent", member, role })));
    assert(await role.isEnabled());
    assert.deepEqual(errors, []);
    await page.close();
    console.log(width, "portal App grant and removal passed");
  }
} finally {
  await browser.close();
}
