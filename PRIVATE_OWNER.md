# 本地所有者的私库操作

只在可信 Linux 本机使用。一个操作系统账户对应一个所有者。工作区根、工作区、agents、目标 Agent 目录及数据目录须归该账户所有，组和其他用户不可写。数据目录须事先建好。不要把这个命令放进 Web 服务、共享执行账户或 Agent 可自行调用的工具中。它不会签发线上权限、改变宿主配置或启停进程。

```bash
owner() {
  python3 -m ledger.private_owner --data "$MARS_DATA" --workspace-root "$WORKSPACE_ROOT" \
    --issuer "$ISSUER" --workspace "$WORKSPACE_ID" --agent "$AGENT_ID"
}
echo '{"action":"status"}' | owner
```

每次从标准输入读取一个 JSON 对象。状态保存在目标 Agent 的 `.mars-personal.json`，与两个记忆目录分离。不得手动编辑状态或在切换中更换数据目录。操作失败、丢失响应或换终端后先用 status 读取当前状态。所有修改和读取都携带最新配置 revision。首次为 0。记忆修订是另一个字段，放在 command 内。

## 切入和恢复

1. 完成编辑并在宿主停止目标 Agent，核实写入已停。此时才提交 `{"action":"stop","revision":0,"reason":"manual","confirmedStopped":true}`。配置停机可用 configuration。回执是本地操作者的明确确认，不能替代远程宿主证明。
2. 后续切换操作带上当前 revision、stopId 和 restartEpoch，后两者来自 stop.id 和 stop.epoch。执行 switch 时附上本机安装的标识 installation（UUID）。核对返回的 space 和 manifest。
3. switching 暂停私有操作。执行 confirm 再核对原始记录和副本，或 cancel 放弃。两者都要附上当前 installation 和 space。手动停止始终保留。自行在宿主完成启动后，用 started 和 confirmedStarted 为 true 记录完成，旧停止回执随即失效。
4. 重新安装后，确认已经停止，执行 reconnect，提供原 installation、space 和 newInstallation（UUID）。只可重连原绑定。未配置保持 native。已选私库不可用时不回写原生文件。
5. 回滚前先停写，提交 restore，带停止回执、installation、space 和 revision。若状态是 preparing，附上当前 freezeId 用 confirm 重试暂存或 cancel 取消。rollback 还要附上 stage。核对暂存、版本和冻结后才 confirm。目录交换前可 cancel，交换中断后只能用原回执继续。完成后保留 backup 和冻结，操作员核实后恢复原生来源。

## 编辑与简报

在 mars 状态提交 memory 或 brief 时带当前 revision 和 installation，无需停止回执。示例中的安装 ID 和版本须替换。

```json
{"action":"memory","revision":3,"installation":"44444444-4444-4444-8444-444444444444","command":{"operation":"list","offset":0}}
```

command 支持 list、search、get、history、save 和 archive。分页用返回的 nextOffset。新增用 revision 为 new，编辑和归档用对应记录的 revision。编辑会话记录时提交原 conversationId。读取全部会话需要在所有者的 list、get 或 history 中明确设置 allConversations。

```json
{"action":"brief","revision":3,"installation":"44444444-4444-4444-8444-444444444444","conversations":[],"budget":4096}
```

冷启动及恢复时由本机调用方提供真实会话集合，来源不明确传空数组。仅有一个会话时可包含该会话的有效条目，其他情况只给全局记忆。偏好优先，按 key 去重。text 是字节预算内的历史参考，incomplete 表示需另查完整记录。不会自动向宿主注入文本。

在仓库根运行 `python3 tests/private_owner_smoke.py` 可复验本地所有者、恢复、并发和会话行为。
