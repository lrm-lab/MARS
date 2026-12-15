// Optional, offline before-cleanup check. Only synthetic records in a disposable root.
// bun tests/legacy_pause.ts /absolute/path/to/packages/daemon /absolute/path/to/computer-0.1.48
import { strict as assert } from "node:assert";
import { execFileSync } from "node:child_process";
import { mkdtemp, mkdir, rm } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { randomUUID } from "node:crypto";

const [daemon, binary] = process.argv.slice(2);
const { LocalMemoryRuntime } = await import(join(daemon, "src/daemon-runtime/local-memory-runtime.ts"));
const workspaceId = randomUUID(), agent = randomUUID();
const workspaceRoot = await mkdtemp(join(tmpdir(), "mars-pause-"));
const memory = new LocalMemoryRuntime(() => agent, () => ({ workspaceRoot, workspaceId }));
const command = (key: string) => ({
  operation: "save", key, revision: "new", title: "Fixture", content: "Synthetic",
  source: "local test", kind: "decision", applicability: "fixture"
});
function transfer(action: string, file: string) {
  return JSON.parse(execFileSync(binary, ["memory-transfer", action, "--workspace-root", workspaceRoot,
    "--workspace-id", workspaceId, "--agent-id", agent, "--issuer", "https://example.test/oidc",
    "--file", join(workspaceRoot, file)], { encoding: "utf8" }));
}

try {
  await mkdir(join(workspaceRoot, workspaceId, "agents", agent), { recursive: true });
  const accepted = memory.executeForAgent(agent, command("before"));
  await memory.withWritesPaused(agent, async () => {
    await accepted;
    const receipt = transfer("export", "before.json");
    assert.equal(receipt.count, 1);
    await assert.rejects(memory.executeForAgent(agent, command("during")), /memory_unavailable/);
    await assert.rejects(memory.execute(agent, command("during"), ""), /memory_unavailable/);
    const { stage, ...staged } = transfer("stage-restore", "before.json");
    assert.ok(stage);
    assert.deepEqual(staged, receipt);
    assert.deepEqual(transfer("export", "paused.json"), receipt);
  });
  await memory.executeForAgent(agent, command("after"));
  assert.equal(transfer("export", "resumed.json").count, 2);
  console.log("Drained accepted write, refused both paused paths, same staged digest, resumed write.");
} finally {
  await rm(workspaceRoot, { recursive: true, force: true });
}
