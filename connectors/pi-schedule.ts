// The extension supplies the host event on a private pipe. No tool parameter,
// transcript, HTTP request or on-disk cache carries the schedule context.
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const bridge = fileURLToPath(new URL("./pi_schedule.py", import.meta.url));

function openTurn(prompt: string) {
  const child = spawn(process.env.MARS_PYTHON || "python3", ["-I", "-B", bridge],
    {stdio: ["pipe", "pipe", "ignore"]});
  const pending: Array<(value: any) => void> = [];
  let closed = false;
  function close() {
    if (closed) return;
    closed = true;
    child.stdin.destroy();
    child.kill();
    for (const finish of pending.splice(0)) finish(null);
  }
  child.on("error", close);
  child.on("close", close);
  child.stdin.on("error", close);
  createInterface({ input: child.stdout }).on("line", line => {
    try {
      const response = JSON.parse(line);
      pending.shift()?.(response);
    } catch { close(); }
  });
  child.stdin.write(JSON.stringify(prompt) + "\n");
  async function send(data) {
    if (closed) return null;
    return new Promise<any>(resolve => {
      const timer = setTimeout(close, 4000);
      pending.push(value => { clearTimeout(timer); resolve(value); });
      child.stdin.write(JSON.stringify(data) + "\n");
    });
  }
  return { close, send };
}

export function scheduleGuard(pi) {
  const turns = new Map<string, ReturnType<typeof openTurn>>();
  function clear(_event, ctx) {
    const key = ctx.sessionManager.getSessionId();
    turns.get(key)?.close();
    turns.delete(key);
  }
  pi.on("agent_end", clear);
  pi.on("session_before_switch", clear);
  pi.on("session_shutdown", clear);
  pi.on("before_agent_start", (event, ctx) => {
    clear(event, ctx);
    const key = ctx.sessionManager.getSessionId();
    if (key && typeof event.prompt === "string" && event.prompt.trim())
      turns.set(key, openTurn(event.prompt));
  });

  return async function guard(ctx, name, args, binding, execute) {
    const session = ctx.sessionManager.getSessionId();
    const turn = turns.get(session);
    const write = name.endsWith("_remember");
    const correct = name.endsWith("_revise") && args.action === "correct";
    const read = name.endsWith("_read") && args.version === undefined &&
      args.message_id === undefined && args.reference_id === undefined && !args.original && !args.body_offset;
    if (!write && !correct && !read) return execute();
    const scope = binding();
    const key = version => JSON.stringify([scope, args.space, args.id, version]);
    const active = () => turns.get(session) === turn && ctx.sessionManager.getSessionId() === session && scope === binding();
    if (write || correct) {
      let schedule = "unavailable";
      if (turn) {
        const reply = await turn.send([write ? "save" : "correct", key(args.expected_version), args.title, args.body]);
        if (!reply || !active()) throw new Error("Schedule check interrupted. Retry in the current session.");
        if (reply.error) throw new Error(reply.error);
        schedule = reply.schedule;
      }
      const result = await execute();
      return { ...result, details: { ...result.details, schedule } };
    }
    const result = await execute();
    if (turn && !result.isError && active()) {
      const item = JSON.parse(result.content[0].text);
      if (item.id === args.id && item.version != null && !item.truncated && !item.historical &&
          (!item.collection || item.collection === "memories") && typeof item.body === "string" &&
          !item.body_offset && !item.next_body_offset &&
          (item.body_length === undefined || item.body_length === Array.from(item.body).length) &&
          typeof item.title === "string" && (!args.space || item.space_alias === args.space))
        await turn.send(["read", key(item.version), item.title, item.body]);
    }
    return result;
  };
}
