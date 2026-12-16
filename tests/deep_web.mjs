import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import readline from "node:readline";

const { chromium } = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || "playwright");
const data = await mkdtemp(path.join(tmpdir(), "mars-modes-"));
let rankings = 0;
const mock = createServer(async (req, res) => {
  let raw = "";
  req.setEncoding("utf8");
  for await (const chunk of req) raw += chunk;
  const request = JSON.parse(JSON.parse(raw).messages.at(-1).content);
  if (request.rows) rankings++;
  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify({ choices: [{ message: { content: request.rows ?
    JSON.stringify(Array.from({length: 10}, (_, i) => 10-i)) : `测试回答 [${request.evidence.at(-1).id}][99]` } }] }));
});
mock.listen(0, "127.0.0.1");
await once(mock, "listening");
const app = spawn("python3", ["-m","ledger.server","--port","0","--data",data], {
  cwd: path.resolve(import.meta.dirname, ".."),
  env: { ...process.env, LEDGER_AUTO_CRYSTAL:"0", LEDGER_AUTO_DISTILL:"0", LEDGER_AUTO_KNOWLEDGE:"0",
    LEDGER_AI_URL:"http://127.0.0.1:"+mock.address().port, LEDGER_AI_KEY:"", LEDGER_EMBED_MODEL:"", LEDGER_CHAT_MODEL:"fixture" },
  stdio: ["ignore", "pipe", "inherit"],
});
let browser;
try {
  const [line] = await once(readline.createInterface({input: app.stdout}), "line");
  const url = line.split(" ").at(-1);
  const home = process.env.MARS_LOCAL_WEB ? url + "/app/local.html" : url;
  const token = (await readFile(path.join(data,"access-token"),"utf8")).trim();
  for (let n=0; n<14; n++) {
    const res = await fetch(url+"/api/entries", {method:"POST",
      headers:{Authorization:"Bearer "+token,"Content-Type":"application/json"},
      body:JSON.stringify({title:"文档 "+n,body:"周会安排 "+n})});
    assert.equal(res.ok,true);
  }
  const post = async (route, data) => {
    const response = await fetch(url + "/api/" + route, {
      method: "POST",
      headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
    assert.equal(response.status, 200, route);
    return response.json();
  };
  const thread = await post("capture", {source:"pi", native_id:"citation", revision:1,
    messages:[{id:"intro",role:"user",text:"项目会议"},
              {id:"decision",role:"assistant",text:"北辰复核定在周四。"}]});
  browser = await chromium.launch({ executablePath:process.env.LEDGER_CHROMIUM });
  for (const width of [390,1280]) {
    const page = await browser.newPage({locale:"zh-CN",viewport:{width,height:850}});
    page.setDefaultTimeout(8000);
    await page.goto(home);
    await page.getByRole("heading",{name:"总览",exact:true}).waitFor();
    const search = page.getByRole("searchbox");
    await search.fill("周会安排");
    await search.press("Enter");
    const mode = page.getByRole("combobox",{name:"检索模式"});
    assert.equal(await mode.inputValue(),"basic");
    const result = page.waitForResponse(r => r.url().includes("mode=deep"));
    await mode.selectOption("deep");
    const body = await (await result).json();
    assert.equal(body.items.length,10);
    assert.equal(body.mode,"deep");
    assert.equal(await mode.locator('option[value="ces"]').textContent(), "互补深搜（实验）");
    const upgraded = page.waitForResponse(r => r.url().includes("mode=ces"));
    await mode.selectOption("ces");
    const six = await (await upgraded).json();
    assert.equal(six.items.length,10);
    if (six.six_unavailable) {
      assert.equal(six.mode,"deep");
      assert.ok(!process.env.REQUIRE_DEEP6);
      await page.getByText(/未能加载六路组件/).waitFor();
    } else {
      assert.equal(six.mode,"ces");
      assert.equal(six.signal_counts.bm,14);
      assert.equal(six.selection,"no_context");
      await page.getByText(/末两条缺少对话信息/).waitFor();
    }
    await page.goto(home+"#ask");
    await page.locator("textarea[name=question]").fill("周会安排");
    assert.equal(await mode.inputValue(),"basic");
    for (const [key,n] of [["basic",8],["deep",10],["ces",10]]) {
      await mode.selectOption(key);
      const answer = page.waitForResponse(r => r.url().endsWith("/api/ask"));
      await page.getByRole("button",{name:"提问",exact:true}).click();
      const reply = await (await answer).json();
      assert.equal(reply.sources.length,n);
      if (key === "ces") assert.equal(reply.mode,six.mode);
      assert.equal(reply.answer, `测试回答 [${n}][?]`);
      const inline = page.locator("form .prose a");
      await page.getByRole("link", {name:`[${n}]`, exact:true}).waitFor();
      assert.equal(await inline.count(), 1);
      const target = "#memories/" + reply.sources.at(-1).id;
      assert.equal(await inline.getAttribute("href"), target);
      assert.equal(await page.locator("form .source-row a").last().getAttribute("href"), target);
      await page.getByText(/引用或记录编号无法核实/).waitFor();
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    // Exercise both links, including the precise message in the cited thread.
    for (const selector of ["form .prose a", "form .source-row a"]) {
      await page.goto(home+"#ask");
      await mode.selectOption("basic");
      await page.locator("textarea[name=question]").fill("北辰复核");
      await page.getByRole("button",{name:"提问",exact:true}).click();
      const link = page.locator(selector);
      assert.equal(await link.getAttribute("href"), "#threads/"+thread.id+"/decision");
      await link.click();
      await page.locator(".message.cited").getByText("北辰复核定在周四。").waitFor();
    }
    await page.close();
  }
  assert.equal(rankings,8);

  // Only one title matches. The answer must still cite both sides of the conflict.
  await post("entries", {title: "AlphaRetention", body: "Redis | TTL = 10 min"});
  await post("entries", {title: "BetaRetention", body: "Redis 的 TTL 改为 20 分钟。"});
  for (const mode of [undefined, "basic", "deep", "deep6", "ces"]) {
    const answer = await post("ask", {question: "AlphaRetention", mode});
    assert.deepEqual(answer.sources.map(item => item.title).sort(), ["AlphaRetention", "BetaRetention"]);
  }
  console.log("Basic/deep local HTTP and browser checks passed");
} finally {
  if (browser) await browser.close();
  mock.close();
  app.kill();
  await rm(data,{recursive:true,force:true});
}
