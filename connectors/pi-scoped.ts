import { scheduleGuard } from "./pi-schedule.ts";
import { readFileSync, statSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { execFile, spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const bridge = fileURLToPath(new URL("./scoped_mcp.py", import.meta.url));

function request(method, params = {}) {
  return JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }) + "\n";
}

export default function marsSpaces(pi) {
  const profile = process.env.MARS_PROFILE;
  if (!profile) return;
  const python = process.env.MARS_PYTHON || "python3";
  const command = [bridge, "--profile", profile];
  const specs = spawnSync(python, command, {
    input: request("tools/list"), encoding: "utf8", timeout: 4000, maxBuffer: 1024 * 1024,
  });
  if (specs.error || specs.status !== 0) return;
  const tools = JSON.parse(specs.stdout).result.tools;
  const guard = tools.some(tool => tool.name === "mars_remember") ? scheduleGuard(pi) : null;
  for (const tool of tools) {
    pi.registerTool({
      name: tool.name,
      label: tool.name,
      description: tool.description,
      parameters: tool.inputSchema,
      async execute(_id, args, signal, _update, ctx) {
        try {
          const binding = () => {
            const selected = JSON.parse(readFileSync(profile, "utf8")).spaces[args.space];
            if (!selected) throw new Error("Unknown space");
            return [profile, resolve(dirname(profile), selected.token_file)].map(path => {
              const info = statSync(path, { bigint: true });
              return [info.dev, info.ino, info.ctimeNs].join(":");
            }).join("/");
          };
          const execute = async () => {
            const response: string = await new Promise((resolve, reject) => {
              const worker = execFile(python, command, {
                signal, timeout: 10000, maxBuffer: 1024 * 1024,
              }, (error, stdout) => error ? reject(error) : resolve(stdout));
              worker.stdin?.on("error", () => {});
              worker.stdin?.end(request("tools/call", { name: tool.name, arguments: args }));
            });
            return { ...JSON.parse(response).result, details: {} };
          };
          return guard ? await guard(ctx, tool.name, args, binding, execute) : await execute();
        } catch (error) {
          if (/recurrence|Schedule check/.test(error.message))
            return { content: [{ type: "text", text: error.message }], details: {}, isError: true };
          return { content: [{ type: "text", text: "MARS Space connector request failed" }],
            details: {}, isError: true };
        }
      },
    });
  }
}
