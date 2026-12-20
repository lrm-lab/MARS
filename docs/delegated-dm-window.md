# 单人私信试验窗口准备表

仅用于获准合成窗口。记录时间、工作区和回合别名、构建号、脱敏证据引用与实际结果。不要记录绑定内容、令牌、配对码或原始身份。下表列出预期，现役结果待填。

| 检查项 | 取证与判定 | 现役实测 |
|---|---|---|
| 目标版本 | 核对目标工作区的 Web、实际接收本轮消息的 Daemon 构建（含 #533）、CLI 版本和 MARS 镜像。分别记录，不用源码版本代填。 | |
| 绑定文件 | 在相同挂载与用户命名空间内核对实际进程 UID/GID 10001:10001，确认 /run/secrets/mars_delegated_dm 为只读挂载，且该身份可以实际打开并读取。只记录布尔结果。 | |
| 授权范围 | 批准的合成 A、Agent、单人 DM、工作区与空白个人空间匹配。设备白名单获准，绑定未过期，旧 private.* 试验关闭。B 不在绑定内。 | |
| 现役 #533 启动动作清单 | 记录目标 Agent 启动时实际预取并展示的 MARS 动作全名及缺项。启动摘要可能被截断，旧会话可能保留原提示。 | |
| 现役 #533 窗口内实时清单 | 在同一目标 Agent 执行下方只读列举，记录实际全部动作名。基础三项加下方四项，其他已启用功能另列。 | |
| 实际调用 | 由 A 在获准单人私信明确要求记住周五交周报。记录实际被选中的动作、正确库和 ID 别名、版本及签发关联事件，另核 B 拒绝。清单存在不代表调用已获授权。 | |
| 到期及撤销 | 到期后重新列举全部动作，四个 personal.* 均应消失。旧有效签名重放应拒绝，写入中到期应回滚。拆除覆盖后路径为 404。设备逐端撤权另验。 | |

**文件检查。** 在目标容器中以实际服务身份运行下列只读检查。rootless 映射可能改变宿主看到的 UID。配置解析无法证明可读性。失败时保留阻断结果，不要输出文件内容、放宽权限或直接改属主。

~~~python
import os
import stat

path = "/run/secrets/mars_delegated_dm"
identity = (os.geteuid(), os.getegid()) == (10001, 10001)
readonly = readable = False
if identity:
    try:
        readonly = bool(os.statvfs(path).f_flag & os.ST_RDONLY)
        if stat.S_ISREG(os.stat(path).st_mode):
            with open(path, "rb") as binding:
                readable = bool(binding.read(1))
    except OSError:
        pass
print(dict(identity=identity, readonly=readonly, readable=readable))
raise SystemExit(0 if identity and readonly and readable else 1)
~~~

**动作检查。** 先用 coforge app list 核对目标安装、访问状态和实际 App key，再在该 Agent 内用以下命令列举。只有取回结果后才填写现役清单。未安装、未授权或没有清单应分别记录。

~~~bash
coforge app invoke "$APP_KEY" --list-actions --json
~~~

基础动作为 spaces.list、memory.search、memory.read。窗口增加 personal.search、personal.read、personal.remember、personal.revise。关窗前后都记录完整名称，不能只记数量。清单是公开发现入口，授权由服务端按次判断。绑定配置和权限范围见[接线说明](delegated-dm-local.md)。
