# 独立预发的逐条授权

`note-access.yaml` 只设置 `MARS_NOTE_ACCESS=enabled`。默认文件不引用它。仅供单独批准的合成双 Agent 私信窗口使用。它既不签发设备凭据，也不会自动给 Agent 授权。窗口和应用入口由发布负责人协调。此文没有授权任何环境变更。

## 与既有配置的关系

| 组合 | 动作与权限 |
|---|---|
| 托管服务 + graph.yaml | 四个团队只读动作是 spaces.list、memory.search、memory.read 和 graph.query。保留原图谱组名单。无图谱时前三项仍可用。 |
| 另加 personal-clients.yaml | 允许名单内的本人批准只读设备。设备通过独立接口读个人空间，不增加 App 动作。 |
| 单 Agent 试验 | 仍用 delegated-dm.yaml 和原单条绑定，包含 space。不能叠加 note-access.yaml，也不能混用双 Agent 字段。单条路径不具备按版本授权语义，不应作为双 Agent 的回退方式。 |
| 双 Agent 试验 | 默认个人空间和双绑定生效时，在窗口内增加 personal.search、personal.read、personal.remember 和 personal.revise。清单共八项，实际调用还需本人确认、匹配的签发身份和当轮状态。逐条授权不再增加动作。 |
| 双 Agent + note-access.yaml | 本人可将指定手写记录的当前版本只读授给一个已连接 Agent。更正后重新授权。若还要指定设备一次性更正 Agent 的记录，需要另行启用 personal-writes.yaml 并由本人批准写设备和该版本。 |

## 离线核验

在干净源码目录用 Linux、Python 3.12、Docker Compose v2 及支持用户和挂载命名空间的 Bubblewrap 运行。检查器使用 /usr/bin/python3 和合成文件，仅执行 Compose config，不启动容器、不读取部署目录、.env 或任何真实凭据。没有这些依赖时不能将检查记为通过。

```sh
python3 -IB deploy/staging/check_note_access.py
```

- 依次核对 compose.yaml、hosted.yaml、postgres.yaml、graph.yaml、personal-clients.yaml、default-personal.yaml、delegated-dm.yaml。仅在这次试验明确追加 note-access.yaml。设备写入另选。不得混入 private-trial.yaml 或 private-tools.yaml。检查器比较增加前后完整配置，唯一差异必须是逐条授权开关。
- 复用原签发方、客户端和应用来源。MARS_PERSONAL_ACCOUNTS 必须含绑定中**同一对** workspace 与 owner。绑定只含 workspace、owner、expires_at 和 agents，后者含 product 与 development，各有 agent 和 conversation。均用规范小写 UUID，两个 Agent 和两条单人私信分别不同。到期值为 Unix 整秒，严格晚于当前时间，至多 24 小时。检查器拒绝过期文件。服务可在已关窗状态启动，窗口到期时不再展示或处理个人动作。
- 复用 delegated-dm.yaml 的文件 secret，目标为 /run/secrets/mars_delegated_dm。核对只读挂载、普通文件和容器内有效 UID/GID 10001:10001 的实际读取。脚本只在本机隔离命名空间验证这一条件，包括不可读和挂载可写的反例。真实 rootless UID 映射、文件权限、挂载和容器读取需在获准窗口另验。不能只看声明的 user 或只读根文件系统。不要打印内容、放宽为全员可读或盲改属主。
- 现有 PG 必须有 browser_personal_defaults、browser_dm_grants 和 browser_dm_notes。缺表时停止，不在运行中补表。获准维护时停写并停止全部服务连接，用本版 ledger.pg_migrate 离线 export、verify、add-personal、再次 verify，核对新表和原快照，再启动复验。旧导出器不识别新表，保留新版工具。切后有任何写入或撤权，须另导并核验最新快照。

## 核对四读清单

保留一份升级前的公开清单。升级后重新读取实时清单，并在新会话核对发现结果。相对 PR 55 的图谱版，仅 graph.query 的 input_schema.properties 增加两个可选字段。axis 可取 event 或 recorded，until 是含时区的截止时刻，须与 axis 一并传入。仍只要求 space。对照时先核新增字段，再从清单副本删去这两个字段，剩余 JSON 应与原清单相等。不能仅对照动作数。检查器会核对前三个动作、只读方法、图谱入口和参数，并检查双 Agent 到期前后保留同一组四读定义。

## 退出窗口

1. 在窗口结束前，由本人逐条撤销读权和更正权，再按需撤销试验设备、撤销两个 Agent。验证旧授权无法使用。单纯去掉开关只会暂停入口，同一窗口内重新启用可能恢复已有授权。
2. 只撤 note-access.yaml 时，逐条读和更正都停用，双 Agent 原有范围仍在。要恢复四读，还需撤 delegated-dm.yaml 和试验新增的其他文件，恢复此前核过的配置和清单。保留原有 graph.yaml。若原先有 personal-clients.yaml，保留原名单和旧只读凭据。若原先没有则一并撤去。
3. 分开复验四个团队接口的实际返回、禁用后的私信入口，以及保留的只读设备按原 ID 和版本读取。确认没有多余写权限，核对实时清单与新会话启动清单，避免沿用缓存结果。
4. 同版关闭试验权限后，graph.query 仍应提供 axis 和 until。复验只传 space 的旧调用，再用两轴按原组 ID 和版本读回。若另行回退到 PR 55 镜像，保留原图谱配置，刷新实时清单和新会话，核对完整清单恢复到升级前、两字段消失、旧调用仍成功、传双轴参数返回 400。继续核对撤权结果。不能用移除 graph.yaml 恢复旧版四读，那会同时移除图谱入口。
