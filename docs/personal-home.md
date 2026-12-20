# CoForge 门户的默认个人空间

本地候选。托管模式显式加入 deploy/staging/default-personal.yaml，或设置 MARS_DEFAULT_PERSONAL=enabled。关闭时沿用原清单。新 PostgreSQL 初始化包含默认表，旧库缺表时禁止开启。仅在获准停服、已用同版工具离线 export 和 verify 后，使用 python3 -m ledger.pg_migrate add-personal --offline 补表，再 verify、启动。恢复用同版导出或升级前备份，旧版迁移工具不认识新增表。SQLite 打开目录时建表。功能关闭不会删除记录。

登录门户后，GET /coforge/personal-spaces 带会话 Cookie、X-MARS-Workspace 和 X-MARS-Member。服务端重新核对真人身份，在签发方、工作区、用户组成的同一个锁内读取和初始化。无个人库时创建“个人空间”，已占名则顺延。已有一个则沿用，多个库时不猜测。只计算本人拥有的 user 类型，保留完整清单和共享空间。旧客户端无身份头只列举。达到原有 50 库上限且全是自建共享库时返回 409。

默认项排首位并附 is_default=true。顶层 default_space 为 ID 或 null，default_revision 是不透明的清单版本。needs_default=true 时仅把本人 user 库列为候选，暂不按顺序跳转。本人明确选择后，同源 POST /coforge/personal-spaces/{space}/default 携同样的头和 {"revision":"原版本"}，返回新清单。错误账号或工作区 412，不属于本人或类型不符 404，过期选择或试图覆盖已设默认 409，刷新清单。无后续静默切换。设默认不签发设备、Agent 或小组权限。
