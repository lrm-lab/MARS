# Codex 周期校验

普通 `mars codex` 仍只为本次运行注册 MCP。单独 MCP 不知道用户原话。启用钩子前，请先核对 [Codex 的钩子来源和信任要求](https://developers.openai.com/codex/hooks/)。不建议用自动信任选项启动日常会话。

已由用户选择并信任的普通 MARS 钩子可直接配合本地 MCP 使用。已有完整钩子同时具备启动上下文、召回提示和可选采集功能。只想校验周期时，不要为此安装整套钩子。

## 仅校验的可选配置

以下为专用 Codex 环境的 hooks.json 示例。仅当用户明确希望在该环境启用时，由用户或宿主合并这些条目并审阅信任。换成已安装的 mars 绝对路径，路径含空格须按所在 shell 正确引用。不要覆盖现有文件或重复注册同一事件。此配置在移除前持续有效，删除这两条命令即可移除。未获信任时跳过。

```json
{
  "hooks": {
    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "/absolute/path/to/mars _hook UserPromptSubmit --schedule-only", "timeout": 3}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "/absolute/path/to/mars _hook Stop --schedule-only", "timeout": 3}]}]
  }
}
```

这两个处理器只计算和清理当轮判据，不读取对话历史、不注入启动上下文、不触发召回或采集。个人设备仍需独立授权。专用 Agent 使用原有 private_codex 配置生成器，仅在 tools 已明确开启时生成提交和清理命令。不开 capture 时 Stop 只清理。不要把个人配置复制到 Agent。

## 支持范围

- 在 Linux 上实测 Codex CLI 0.177.3。提交钩子和 stdio MCP 须共享同一用户、临时目录、直接父进程、私库选择、会话及轮次。工具参数不能提供原话。元数据不用于登录、选库或扩大私库会话授权。
- 临时目录 mars-turns-UID 权限 0700，判据文件 0600。仅有轮次摘要、频率枚举和三个布尔标记，无正文、时间点、明文会话 ID。新轮替换，Stop 清理，崩溃残留 15 分钟后失效，下次提交时清除。依赖本机同一用户的受信进程，不作为权限边界。
- 每个 MCP 进程在当轮只缓存最多 64 条完整直读的周期摘要，同一空间别名、ID 和预期版本才可继承。可信单事项只改时刻且允许沿用原周期时，未在当轮完整直读会返回 unsupported 并提示先读。历史、截断页和搜索结果不能证明原周期。多页长文当前无法满足这项检查，不能用最后一页或自报长度代替。私库保留原 key 与修订号语义。撤回不做周期检查。
- 写改结果的 MCP 元数据 `mars/schedule` 为 ok、unsupported、missing、lost 或 unavailable。中间三种在提交前拒绝，应按原要求改正标题正文，保留同一 ID 和版本条件。没有可信输入、标识不匹配、判据过期或多事项无法跨进程匹配时，unavailable 仍走原接口及权限检查，可能写入，不能计作校验通过。客户端可能不显示元数据。
