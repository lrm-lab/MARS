import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createRequire } from "node:module";
import path from "node:path";
import readline from "node:readline";

const { chromium } = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || "playwright");
const app = spawn("python3", ["-c", `
import sys
sys.path.insert(0, "tests")
from model_setup_smoke import fixture, wizard
with fixture(), wizard.server() as http:
    print(f"http://{http.host}/#{http.key}", flush=True)
    http.serve_forever()
`], {cwd: path.resolve(import.meta.dirname, ".."), stdio: ["ignore", "pipe", "inherit"]});

let browser;
try {
  const stream = readline.createInterface({input: app.stdout});
  const [url] = await once(stream, "line");
  browser = await chromium.launch();
  for (const [width, colorScheme] of [[390, "light"], [1280, "dark"]]) {
    const page = await browser.newPage({viewport: {width, height: 820}, colorScheme});
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.goto(url);
    if (width === 1280) await page.click("#refresh");
    await page.waitForSelector("#local");
    assert.equal(new URL(page.url()).hash, "");
    assert.match(await page.textContent("#local"), width === 390 ? /确认下载/ : /验证本机/);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    async function shot(name) {
      if (process.env.SETUP_SHOTS) await page.screenshot({
        fullPage: true, path: path.join(process.env.SETUP_SHOTS, `${name}-${width}.png`),
      });
    }
    await shot("plan");
    await page.click("#local");
    await page.waitForSelector(".done");
    assert.match(await page.textContent("#command"), /--ollama/);
    assert.match(await page.textContent("#status"), /10.*ces.*retained/);
    assert.equal(await page.locator("#counts span").count(), 6);
    assert.equal(await page.locator(".available").count(), 2);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await shot("result");
    assert.deepEqual(errors, []);
    await page.close();
    console.log(width, colorScheme, "setup, model reuse and source check passed");
  }
} finally {
  await browser?.close();
  app.kill();
}
