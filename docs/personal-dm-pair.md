# 一个个人空间，两名受限 Agent

这是独立的本地候选。原单 Agent 试验使用 eb0d446，继续独立验收。两种配置互斥。原路径按签发方、工作区、Agent、发言人、单人私信绑定到一个库，可操作其中有创建回执的手写和旧委托记录。标签只参与检索，不能限制按 ID 读取或修改。

## 门户交互

1. [默认空间](personal-home.md)由登录后的带身份头清单确定。本人有多个旧库时显式选定一个。默认库没有 Agent 权限。
2. 仅当前获准本人的默认 user 项有 dm_agents=true。GET /coforge/personal-spaces/{space}/dm-agents 使用已有 Cookie 和 X-MARS-Workspace、X-MARS-Member。返回 space、revision、expires_at（Unix 秒）和 items。每项包含 agent（完整 UUID）、scope（product 或 development）、state（pending、connected、revoked、expired）和 permissions（search、read、remember、revise）。按 scope 识别，不能靠数组顺序。
3. 显示本人空间、两名 Agent、各自范围和权限、到期时间。本人一次确认后，同源 POST 到同一路径，发送 {"action":"confirm","revision":"原版本"}。仅在两项均待确认时原子开通。connected 表示本人授权，每次调用仍需平台签发的有效当轮身份和实时状态。
4. 逐个撤回用 {"action":"revoke","agent":"指定 UUID","revision":"当前版本"}。返回完整新视图，重新 GET 比对。撤权不删笔记，同窗口不能靠重复确认恢复。未登录 401，过期写或错误来源 403，非本人、未开放或非默认库 404，过时操作 409，身份头缺失或与会话不一致 412。身份变化应重新核对，不能自动重放。
5. 用户分别在专属私信中明确说“记住，周报 09:00”和“记住，周报 10:00”。personal.remember 仅收 title、body、intent（固定 remember）和 Idempotency-Key。未授权 403，缺少意图或附加范围、来源、标签 400。重试沿用同一键。同 Agent 同键改正文 409，更正用 personal.revise。签名证明真人和当前 DM 回合，不含真人原文。intent 是调用端声明，不能证明原话。自然语言选工具、普通闲聊不调用、含否定或引用时不调用仍须真实窗口核验。若要求服务端独立证明原话，需要可信的上游意图证据。

## 数据范围

签名身份和固定用途共同产生不可由调用参数覆盖的来源，格式为 dm-product- 或 dm-development- 加 25 个字符。来源绑定签发方、工作区、本人、Agent、私信与用途。换人、换私信或换用途后不能读旧身份的记录。更正保留来源。服务端先做来源等值筛选再分页，直读、修改、撤回和幂等键也按来源限定。跨范围读改撤与缺失记录同为 404。旧单 Agent 路径不能读取这些新来源。个人设备仍按本人的整库当前记录只读，返回 scope 标明产品或开发。个人网页可读改两者。不同于 Agent 私库，也不新增团队可见性。

每次操作核本人默认库、独立授权、平台当轮状态与过期时间。读完成时重查授权。写入在事务内复核，授权锁与撤回共用。远端状态查询期间本地撤权可先提交，此时写事务及幂等回执一起回滚。PostgreSQL 最后检查复用写连接。平台状态查询与本地提交之间仍有时间差。

## 仅供获准合成窗口的配置说明

在原专用 staging 的 hosted、postgres、personal-clients、delegated-dm 配置上叠加 default-personal.yaml，保留既有 graph。个人账号白名单、签发方、应用来源和单人 DM 条件不变。旧 PG 需用本候选离线 add-personal 一次创建 browser_personal_defaults 和 browser_dm_grants，操作边界见默认空间说明。不做在线建表。仅启用默认功能不需要 DM 绑定。

双 Agent 使用以下占位结构替换原单条绑定文件，不能混入原 space 等字段。值替换为真实获准的规范小写 UUID 和不超过 24 小时的到期秒。绑定文件由服务读取，确认容器 UID 10001 可读，不公开文件。两个 Agent 和两个私信均须不同。

~~~json
{
  "workspace": "<workspace>",
  "owner": "<human>",
  "expires_at": 0,
  "agents": {
    "product": {"agent": "<product-agent>", "conversation": "<product-dm>"},
    "development": {"agent": "<development-agent>", "conversation": "<development-dm>"}
  }
}
~~~

同一配置重启会保留确认和撤回状态。改变时段或任一绑定必须重新确认。结束时先撤双方并核拒绝，再移除私信配置，核实实时动作清单恢复原状。恢复旧备份要先关闭 DM 或更换新窗口，避免恢复旧授权快照。实际部署、真实私信和权限操作另走窗口。
