import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readdir, readFile, rm, utimes, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { homedir, tmpdir } from "node:os";
import path from "node:path";
import readline from "node:readline";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.LEDGER_PLAYWRIGHT || "playwright");
const root = path.resolve(import.meta.dirname, "..");
const data = await mkdtemp(path.join(tmpdir(), "ledger-web-test-"));
const testHost = process.env.LEDGER_TEST_HOST || "127.0.0.1";
const noLogin = process.env.LEDGER_TEST_NO_BROWSER_LOGIN === "1";
const installed = process.env.MARS_TEST_BIN;
const app = spawn(installed || "python3", [...(installed ? ["serve"] : ["-m", "ledger.server"]),
  "--host", testHost, "--port", "0", "--data", data,
  ...(noLogin ? ["--no-browser-login"] : [])], {
  cwd: installed ? data : root, stdio: ["ignore", "pipe", "inherit"],
});
let browser;
try {
  const stream = readline.createInterface({ input: app.stdout });
  const [line] = await once(stream, "line");
  const url = line.split(" ").at(-1);
  const home = process.env.MARS_LOCAL_WEB ? url + "/app/local.html" : url;
  const token = (await readFile(path.join(data, "access-token"), "utf8")).trim();
  async function api(route, method = "GET", payload) {
    const response = await fetch(url + "/api/" + route, {
      method, headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: payload == null ? undefined : JSON.stringify(payload),
    });
    const body = await response.json();
    assert(response.ok, JSON.stringify(body));
    return body;
  }
  assert.equal((await fetch(url + "/api/health")).status, 401);
  assert.equal((await fetch(url + "/api/health", { headers: { Origin: "http://example.com" } })).status, 403);
  let httpCredentials;
  if (noLogin) {
    const homepage = await fetch(url);
    assert.equal(homepage.status, 200);
    assert.equal(homepage.headers.get("WWW-Authenticate"), null);
  } else if (testHost !== "127.0.0.1") {
    const unauthenticated = await fetch(url);
    assert.equal(unauthenticated.status, 401);
    assert(unauthenticated.headers.get("WWW-Authenticate").startsWith("Basic "));
    const password = (await readFile(path.join(data, "web-access-token"), "utf8")).trim();
    httpCredentials = { username: "ledger", password, origin: url };
  }
  const backend = await api("capture", "POST", { source: "thirdparty-agent", native_id: "portable-adapter", revision: 1,
    messages: [{ id: "one", role: "user", text: "如何集成测试", time: "" },
      { id: "two", role: "assistant", text: "接入独立数据目录", time: "" }] });
  assert(backend.saved);
  const pi = await api("capture", "POST", { source: "pi", native_id: "pi-browser-fixture", revision: 2,
    messages: [{ id: "one", role: "user", text: "数据库的选择", time: "" },
      { id: "two", role: "assistant", text: "确定使用 SQLite 保存本地记忆。", time: "" },
      ...Array.from({ length: 35 }, (_, index) => ({ id: `progress-${index}`, role: "assistant", text: `进度 ${index}` })),
      { id: "cited-end", role: "assistant", text: "发布审批人是林。", time: "" }] });
  assert(pi.saved);

  const cache = path.join(homedir(), ".cache/ms-playwright");
  let executablePath = process.env.LEDGER_CHROMIUM;
  if (!executablePath) {
    const install = (await readdir(cache)).filter(item => item.startsWith("chromium_headless_shell-")).sort().at(-1);
    const directory = path.join(cache, install);
    const executable = (await readdir(directory, { recursive: true }))
      .find(file => /\/(chrome-headless-shell|headless_shell)$/.test(file));
    executablePath = path.join(directory, executable);
  }
  browser = await chromium.launch({ headless: true, executablePath });
  const page = await browser.newPage({ locale:"zh-CN", viewport: { width: 1440, height: 1000 }, httpCredentials });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.goto(home);
  await page.getByRole("heading", { name: "总览", exact: true }).waitFor();
  await page.getByRole("link", { name: /数据库的选择/ }).click();
  await page.getByText("确定使用 SQLite 保存本地记忆。", { exact: true }).waitFor();
  await page.getByRole("button", { name: "提炼记忆", exact: true }).click();
  let dialog = page.getByRole("dialog");
  await dialog.getByLabel("标题").fill("存储决策");
  await dialog.getByLabel("正文").fill("先用 SQLite，保留事务一致性。");
  await dialog.getByLabel("类型").selectOption("decision");
  await dialog.getByLabel("标签（逗号分隔）").fill("数据库, 本地");
  await dialog.getByLabel("置顶到启动简报").check();
  await dialog.getByRole("button", { name: "保存", exact: true }).click();
  await page.getByRole("heading", { name: "存储决策", exact: true }).waitFor();
  const held = (await api("search?collection=memories&q=存储决策")).items[0];
  assert.equal(held.origin, pi.id);
  assert(held.pinned);

  await page.getByRole("button", { name: "编辑", exact: true }).click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("正文").fill("先用 SQLite，以 WAL 支持并行读取。");
  await dialog.getByRole("button", { name: "保存", exact: true }).click();
  await page.getByLabel("记录详情").getByText("先用 SQLite，以 WAL 支持并行读取。", { exact: true }).waitFor();
  await page.getByRole("button", { name: "查看版本" }).click();
  await page.getByText(/· 存储决策/, { selector: "summary" }).waitFor();
  assert.equal((await api("entries/" + held.id + "/versions")).length, 1);

  const search = page.getByRole("searchbox");
  await search.fill("并行读取");
  await search.press("Enter");
  await page.getByRole("link", { name: /存储决策/ }).waitFor();
  await search.fill("发布审批人是谁");
  await search.press("Enter");
  await page.getByRole("link", { name: /发布审批人是林/ }).click();
  await page.locator(".message.cited").getByText("发布审批人是林。", { exact: true }).waitFor();
  await page.getByRole("link", { name: "启动简报" }).click();
  await page.getByLabel("目标、优先事项与偏好").fill("本周要验证跨工具检索。");
  await page.getByRole("button", { name: "保存简报" }).click();
  await page.getByText("启动简报已保存").waitFor();

  await page.getByRole("link", { name: "知识图谱" }).click();
  const nativeGraph = !!process.env.MARS_LOCAL_WEB;
  await page.locator(nativeGraph ? ".kg-map svg" : "canvas").waitFor();
  await page.getByLabel("打开一条图谱记录").selectOption(held.id);
  await page.getByRole("heading", { name: "存储决策", exact: true }).waitFor();
  if (nativeGraph) await page.getByRole("button",{name:"关闭详情"}).click();
  await page.getByRole("link", { name: "连接与备份" }).click();
  if (installed) {
    await page.getByText("~/.local/bin/mars pi", { exact: true }).waitFor();
    await page.getByText("~/.local/bin/mars codex", { exact: true }).waitFor();
    assert.doesNotMatch(await page.locator("#content").innerText(), /python3 -m ledger|\.\/connectors/);
  }
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "导出备份" }).click()]);
  assert.equal(download.suggestedFilename(), "memory-ledger-backup.json");
  const backup = await api("export");
  assert.equal(backup.entries.length, 3);
  if (process.env.MARS_LOCAL_WEB) {
    const saved = JSON.parse(await readFile(await download.path(), "utf8"));
    for (const key of ["entries", "versions", "messages", "links", "topic_sources"]) {
      assert.deepEqual(saved[key], backup[key]);
    }
    const previous = await browser.newPage({httpCredentials});
    await previous.goto(url + "/#threads/" + pi.id);
    await previous.locator("#detail").getByText("确定使用 SQLite 保存本地记忆。", {exact:true}).waitFor();
    await previous.close();
  }
  const merge = await api("restore?mode=merge", "POST", backup);
  assert.equal(merge.skipped_entries, 3);
  await page.getByRole("button", { name: "＋ 新空间" }).click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("空间 ID").fill("lab-1");
  await dialog.getByLabel("名称").fill("独立测试");
  await dialog.getByRole("button", { name: "保存", exact: true }).click();
  await page.waitForFunction(() => document.querySelector("#space").value === "lab-1");
  await page.getByRole("link", { name: "对话记录", exact: true }).click();
  await page.getByText("这里暂时没有匹配的记录。").waitFor();
  for (const [title, body] of [["缓存旧决策", "Redis | TTL = 10 min"], ["缓存新决策", "Redis | TTL = 20 min"],
    ["缓存上线核对", "Redis | Checklist = Verify staging instances" ]]) {
    await api("entries", "POST", { space: "lab-1", title, body, knowledge: { entities: [{ name: "Redis", aliases: ["CacheBox"] }] } });
  }
  await page.getByRole("link", { name: "知识图谱" }).click();
  await page.getByRole("heading", { name: "记忆分歧" }).waitFor();
  await page.getByRole("combobox", { name: "处理方式" }).selectOption("newer_current");
  await page.getByText("保存后采用 · 20 min", { exact: true }).waitFor();
  await page.getByRole("button", { name: "保存判断" }).click();
  await page.getByText("已保存分歧判断").waitFor();
  const timeline = page.locator(nativeGraph ? "#content .kg-graph > .kg-time" : "#content .timeline");
  const cap = timeline.locator(nativeGraph ? ".kg-focus h3" : ".time-cap");
  const review = nativeGraph ? timeline.locator(".kg-focus") : timeline;
  const expand = name => nativeGraph ? timeline.locator(".kg-focus summary").filter({hasText:name}) : timeline.getByRole("button",{name});
  await cap.locator("strong").filter({ hasText: "20 min" }).waitFor();
  await expand("修正判断").click();
  await review.getByRole("button", { name: "撤销判断" }).click();
  await timeline.locator(nativeGraph ? "[data-state=disputed]" : ".time-cap.uncertain").first().waitFor();
  await expand("核对分歧").click();
  await review.getByLabel("处理方式").selectOption("newer_current");
  await review.getByRole("button", { name: "保存判断" }).click();
  await cap.locator("strong").filter({ hasText: "20 min" }).waitFor();
  await page.getByRole("button", { name: "综合 3 条证据" }).click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("专题标题").fill("缓存配置参考");
  await dialog.getByRole("button", { name: "保存", exact: true }).click();
  await page.getByRole("heading", { name: "支持来源" }).waitFor();
  await page.getByLabel("记录详情").getByText(/现行值见较新来源/).waitFor();
  await page.getByLabel("记录详情").getByRole("link", { name: /^\[\d\] 缓存新决策$/ }).click();
  await page.getByRole("heading", { name: "缓存新决策", exact: true }).waitFor();
  await search.fill("CacheBox");
  await search.press("Enter");
  await page.getByRole("link", { name: /^缓存配置参考/ }).waitFor();
  await page.getByRole("link", { name: /^缓存上线核对/ }).waitFor();
  const fresh = await browser.newPage({ locale: "zh-CN", httpCredentials });
  await fresh.goto(home + "#overview");
  await fresh.getByRole("heading", { name: "其他有记录的工作空间" }).waitFor();
  await fresh.getByRole("link", { name: "独立测试", exact: true }).click();
  await fresh.waitForFunction(() => document.querySelector("#space").value === "lab-1" && new URLSearchParams(location.search).get("space") === "lab-1");
  await fresh.getByRole("link", { name: /^缓存配置参考/ }).waitFor();
  await fresh.close();

  if (process.env.MARS_LOCAL_WEB) {
    // Hold the first record behind the second one on the same Space.
    const first = Promise.withResolvers(), release = Promise.withResolvers();
    await page.selectOption("#space","default");
    await page.route(u => u.pathname === "/api/entries/" + pi.id &&
      u.searchParams.get("space") === "default", async route => {
      const response = await route.fetch();
      first.resolve();
      await release.promise;
      await route.fulfill({response});
    }, {times:1});
    await page.evaluate(id => {location.hash = "#/threads/" + id}, pi.id);
    await Promise.race([first.promise, new Promise((_, reject) =>
      setTimeout(() => reject(new Error("Expected the first record request in the default space")), 10000).unref())]);
    await page.evaluate(id => {location.hash = "#/threads/" + id}, backend.id);
    await page.locator("#detail").getByText("接入独立数据目录", {exact:true}).waitFor();
    release.resolve();
    await page.waitForLoadState("networkidle");
    assert.ok(!(await page.locator("#detail").innerText()).includes("SQLite"));
    // Switch while a write is in flight. The route and the value belong to the original space.
    await page.locator('[data-view=context]').click();
    await page.locator("#working-briefing").fill("only-default");
    const write = Promise.withResolvers(), finish = Promise.withResolvers();
    await page.route("**/api/spaces/default", async route => {
      write.resolve();
      await finish.promise;
      await route.continue();
    }, {times:1});
    await page.getByRole("button",{name:"保存简报"}).click();
    await write.promise;
    await page.selectOption("#space","lab-1");
    const resolved = page.waitForResponse(r=>r.url().endsWith("/api/spaces/default"));
    finish.resolve();
    await resolved;
    assert.equal((await api("context?space=default")).briefing,"only-default");
    assert.notEqual((await api("context?space=lab-1")).briefing,"only-default");
  }

  const transcript = path.join(data, "reimport.jsonl");
  async function importTranscript(text, modifiedAt) {
    const records = [
      { type: "session", id: "web-reimport", cwd: "/fixture" },
      { type: "message", id: "q", message: { role: "user", content: "核对导入版本" } },
      { type: "message", id: "a", parentId: "q", message: { role: "assistant", content: text } },
    ];
    await writeFile(transcript, records.map(record => JSON.stringify(record)).join("\n"));
    await utimes(transcript, modifiedAt, modifiedAt);
    await page.getByRole("link", { name: "连接与备份" }).click();
    await page.getByRole("button", { name: "导入对话", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("会话文件").setInputFiles(transcript);
    await dialog.getByRole("button", { name: "预览导入" }).click();
    await dialog.getByText(/找到 2 条消息/).waitFor();
    await dialog.getByRole("button", { name: "保存", exact: true }).click();
    return dialog;
  }
  const modifiedAt = 1735689600;
  await importTranscript("最早的正文", modifiedAt);
  await page.getByLabel("记录详情").getByText("最早的正文", { exact: true }).waitFor();
  const conflict = await importTranscript("发生冲突的正文", modifiedAt);
  await conflict.getByText(/相同版本.*内容不同/).waitFor();
  await conflict.getByRole("button", { name: "取消", exact: true }).click();
  await importTranscript("更新后的正文", modifiedAt + 1);
  await page.getByLabel("记录详情").getByText("更新后的正文", { exact: true }).waitFor();
  await page.getByRole("button", { name: /新建记忆/ }).click();
  dialog = page.getByRole("dialog");
  await dialog.getByLabel("标题").fill("补录的决定");
  await dialog.getByLabel("正文").fill("客户评审会的时间是周三。");
  await dialog.getByLabel(/发生时间/).fill("2022-01-05T10:30");
  await dialog.getByRole("button", { name: "保存", exact: true }).click();
  await page.locator(nativeGraph ? ".lm-detail .kg-focus h3" : "#detail .timeline .time-cap").getByText("周三").waitFor();
  await page.getByRole("link", { name: "知识图谱", exact: true }).click();
  await timeline.getByLabel("截至日期").fill("2022-01-06");
  await cap.getByText("周三").waitFor();
  await page.getByText(nativeGraph ? "1 个节点 · 0 条关联" : "筛选结果 · 1 个节点 · 0 条关联").waitFor();
  await timeline.getByLabel("回看视角").selectOption("recorded");
  await timeline.getByText("这个范围内没有可回看的事实。").waitFor();
  await timeline.getByRole("button", { name: "回到现在" }).click();
  await timeline.getByLabel("筛选时间线").fill("客户评审会");
  await cap.getByText("周三").waitFor();
  for (const width of [340, 390, 900, 1440]) {
    await page.setViewportSize({ width, height: 880 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Timeline overflow at " + width);
  }
  assert.deepEqual(errors, []);
  if (process.env.LEDGER_SCREENSHOT) {
    await page.setViewportSize({ width: 390, height: 880 });
    await page.getByRole("link", { name: "总览", exact: true }).last().click();
    await page.getByRole("heading", { name: "总览", exact: true }).waitFor();
    await page.screenshot({ path: process.env.LEDGER_SCREENSHOT });
  }
  console.log("Web flows passed: capture, Spaces, source links, entity search, conflict review, topic synthesis, backup" +
    (httpCredentials ? ", authenticated LAN access" : noLogin ? ", direct browser access" : ""));
} finally {
  if (browser) await browser.close();
  if (app.exitCode === null) { app.kill(); await once(app, "close"); }
  await rm(data, { recursive: true, force: true });
}
