import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFile } from "node:fs/promises";

const { chromium } = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || "playwright");
const browser = await chromium.launch({ headless: true });
const assets = { "/": "hosted.html", "/coforge/portal.js": "hosted.js", "/coforge/portal.css": "hosted.css" };
const member = "30000000-0000-4000-8000-000000000001";
const group = { space: "10000000-0000-4000-8000-000000000002", name: "研发组",
  owner: true, role: "write", kind: "shared" };
const personal = { ...group, space: "20000000-0000-4000-8000-000000000003", kind: "user", name: "个人" };
const root = "/coforge/personal-spaces";
try {
  for (const width of [390, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 844 }, isMobile: width < 500 });
    page.setDefaultTimeout(5000);
    const writes = [];
    const notes = [];
    const publishes = [];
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
      if (path === root) return route.fulfill({ json: { items: [{ ...group, published_search: true }, personal] } });
      if (path === root + "/" + personal.space + "/entries") {
        if (req.method() === "POST") {
          notes.push({ ...req.postDataJSON(), id: "new-note" });
          return route.fulfill({ json: { id: "new-note" } });
        }
        return route.fulfill({ json: { items: notes, next_offset: null } });
      }
      if (path === root + "/" + personal.space + "/entries/new-note") {
        return route.fulfill({ json: notes[0] });
      }
      if (path === root + "/" + personal.space + "/publications/new-note") {
        const payload = req.postDataJSON();
        publishes.push(payload);
        if (payload.confirmation === "first") return route.fulfill({ status: 409, json: {} });
        if (payload.confirmation === "second") return route.fulfill({ json: { published: true, revision: 1 } });
        const recipients = [{ kind: "user", member: "owner", role: "write" }];
        if (publishes.length > 1) recipients.push({ kind: "app_agent", member, role: "read" });
        return route.fulfill({ json: { ...payload, group: group.name, revision: 0, recipients,
          confirmation: publishes.length === 1 ? "first" : "second" } });
      }
      if (path.startsWith(root + "/" + personal.space + "/")) return route.fulfill({ json: { items: [] } });
      if (path === root + "/" + group.space + "/members" && req.method() === "POST") {
        writes.push(req.postDataJSON());
        return route.fulfill({ json: writes.at(-1) });
      }
      if (path === root + "/" + group.space + "/entries" && new URL(req.url()).searchParams.has("published")) {
        const q = new URL(req.url()).searchParams.get("q");
        if (q === "翻页") {
          if (new URL(req.url()).searchParams.get("offset") === "10") {
            return route.fulfill({ status: 409, json: {} });
          }
          return route.fulfill({ json: { items: [{ id: "old", title: "过期条目", excerpt: "待更新" }],
            next_offset: 10, mode: "keyword", fallback: "index_incomplete" } });
        }
        const status = q === "审批" ? { mode: "ces", selection: "retained" } : { mode: "keyword", fallback: "model_error" };
        return route.fulfill({ json: { ...status, items: [], next_offset: null } });
      }
      if (path.startsWith(root + "/" + group.space + "/")) return route.fulfill({ json: { items: [] } });
      return route.abort();
    });
    await page.goto("https://mars.test/");
    await page.locator("#spaces").selectOption(group.space);
    await page.locator("#published-search").check();
    for (const [query, result] of [["审批", "CES 已执行"], ["备用", "已使用关键词检索"]]) {
      await page.locator("#query").fill(query);
      await page.locator("#search button").click();
      await page.locator("#memory-status").filter({ hasText: result }).waitFor();
    }
    await page.locator("#query").fill("翻页");
    await page.locator("#search button").click();
    await page.locator("#more").click();
    await page.locator("#memory-status").filter({ hasText: "重新搜索" }).waitFor();
    assert(await page.locator("#more").isHidden());
    assert.equal(await page.locator("#memories li").count(), 0);
    await page.locator("#search button").click();
    await page.locator("#more").waitFor();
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
    assert(await page.locator("#private-editor").isHidden());
    await page.locator("#spaces").selectOption(personal.space);
    assert(await page.locator("#published-search").isHidden());
    assert(!await page.locator("#published-search").isChecked());
    await page.locator("#private-editor summary").click();
    await page.locator("#private-note input").fill("日程");
    await page.locator("#private-note textarea").fill("私人草稿");
    await page.locator("#private-note button").click();
    await page.locator("#memories summary").waitFor();
    assert.equal(notes.length, 1);
    assert.equal(notes[0].body, "私人草稿");
    assert.match(notes[0].request_id, /^[a-f0-9-]{36}$/);
    assert.equal(await page.locator("#private-note textarea").inputValue(), "");
    await page.locator("#memories summary").click();
    await page.locator("#memories button").click();
    await page.locator("#publish-form select").selectOption(group.space);
    await page.locator("#publish-form input").fill("日程");
    await page.locator("#publish-form textarea").fill("周一开会");
    const confirm = page.locator("#publish-submit");
    await confirm.click();
    await page.locator("#publish-preview").waitFor();
    assert(!(await page.locator("#preview-members").innerText()).includes(member));
    await confirm.click();
    await page.getByText(/请重新预览后确认/).waitFor();
    assert.equal(await page.locator("#publish-form textarea").inputValue(), "周一开会");
    assert.equal(publishes.length, 2);
    await confirm.click();
    await page.locator("#publish-preview").waitFor();
    assert.match(await page.locator("#preview-members").innerText(), /Agent · App 只读/);
    assert((await page.locator("#preview-members").innerText()).includes(member));
    await confirm.click();
    await page.locator("#publication").waitFor({ state: "hidden" });
    const draft = { title: "日程", body: "周一开会", target: group.space };
    assert.deepEqual(publishes, [draft, { ...draft, confirmation: "first" },
      draft, { ...draft, confirmation: "second" }]);
    await page.locator("#spaces").selectOption(group.space);
    assert(await page.locator("#private-editor").isHidden());
    assert.deepEqual(errors, []);
    await page.close();
    console.log(width, "portal App grant, removal, private draft and roster reconfirmation passed");
  }
} finally {
  await browser.close();
}
