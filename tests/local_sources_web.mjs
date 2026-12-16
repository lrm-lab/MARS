import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import readline from "node:readline";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.LEDGER_PLAYWRIGHT || "playwright");
const root = path.resolve(import.meta.dirname, "..");
const data = await mkdtemp(path.join(tmpdir(), "mars-doc-test-"));
const manifest = path.join(data, "sources.json");
const minutes = path.join(data, "评审纪要.md");
const fixture = "其他议题\n评审调整至周五，等待集成测试完成。\n会后跟进";
await writeFile(manifest, JSON.stringify({ default: ["评审纪要.md", "计划.csv"] }));
await writeFile(minutes, fixture);
await writeFile(path.join(data, "计划.csv"), "里程碑,周五");
const server = spawn("python3", ["-m", "ledger.server", "--port", "0", "--data", data,
  "--source-manifest", manifest], { cwd: root, stdio: ["ignore", "pipe", "inherit"] });
let browser;
try {
  const [line] = await once(readline.createInterface({ input: server.stdout }), "line");
  const url = line.split(" ").at(-1);
  const headers = { Authorization: "Bearer " + (await readFile(path.join(data, "access-token"), "utf8")).trim(),
    "Content-Type": "application/json" };
  const memory = await (await fetch(url + "/api/entries", { method: "POST", headers,
    body: JSON.stringify({ title: "星河项目 · 评审时间", body: "评审会改到周五下午，会议地点不变。", kind: "decision" }) })).json();
  const endpoint = url + "/api/entries/" + memory.id + "/references";
  for (const method of ["GET", "POST", "DELETE"]) {
    assert.equal((await fetch(endpoint, { headers, method })).status, 404);
  }
  browser = await chromium.launch({ executablePath: process.env.LEDGER_CHROMIUM, headless: true });
  const page = await browser.newPage({ locale: "zh-CN", viewport: { width: 1350, height: 960 } });
  page.setDefaultTimeout(5500);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const section = page.locator(".file-sources");
  const button = (name, parent = section) => parent.getByRole("button", { name, exact: true });
  await page.goto(url + (process.env.MARS_LOCAL_WEB ? "/app/local.html#/memories/" : "/#memories/") + memory.id);
  const link = async (index, row) => {
    await button("关联文件").click();
    await section.locator("select").selectOption({ index });
    await section.getByLabel("起始行").fill(String(row));
    await section.getByLabel("结束行").fill(String(row));
    await button("预览片段").click();
    await button("确认关联").click();
    await section.getByText("关联资料 · " + (index + 1)).waitFor();
  };
  await link(0, 2);
  await link(1, 1);
  const first = section.locator("article").first();
  await page.reload();
  await first.waitFor();
  assert(!(await section.textContent()).includes("集成测试"));
  await button("查看片段", first).click();
  await first.getByText(/等待集成测试/).waitFor();
  assert(!(await section.textContent()).includes("其他议题"));
  assert(!(await section.textContent()).includes("里程碑"));
  for (const width of [1350, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await first.scrollIntoViewIfNeeded();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    if (process.env.SOURCES_SCREENSHOTS) {
      await page.screenshot({ path: path.join(process.env.SOURCES_SCREENSHOTS, width + ".png") });
    }
  }
  await button("收起", first).click();
  await writeFile(minutes, "新内容");
  await button("查看片段", first).click();
  await first.getByText(/文件已变更/).waitFor();
  assert(!(await first.textContent()).includes("集成测试"));
  await writeFile(manifest, "{}");
  await button("查看片段", first).click();
  await first.getByText(/当前未授权/).waitFor();
  await page.reload();
  await section.getByText("未授权资料").first().waitFor();
  assert(!(await section.textContent()).includes("评审纪要.md"));
  page.once("dialog", dialog => dialog.accept());
  await button("解除关联", first).click();
  await section.getByText("关联资料 · 1").waitFor();
  assert.deepEqual(errors, []);
  console.log("Browser passed: preview, link two files, reload, selective read, desktop/mobile, changed, revoked, unlink");
} finally {
  if (browser) await browser.close();
  if (server.exitCode === null) { server.kill(); await once(server, "close"); }
  await rm(data, { recursive: true, force: true });
}
