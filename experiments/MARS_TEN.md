# MARS 十题独立验收

## 本机实测

在仓库根目录使用 Linux、Python 3.11+、Node、Pi 0.87.1 和已安装 Chromium 的 Playwright。让 Node 能解析 playwright，或用 LEDGER_PLAYWRIGHT 指向该模块。模型入口沿用获准的 Pi 原生 zhizengzeng / deepseek-v4.1-flash。没有授权请只运行离线测试。

```sh
python3 experiments/mars_ten.py local --run /tmp/mars-ten-new
python3 experiments/mars_ten.py local --run /tmp/mars-ten-new --resume
python3 experiments/mars_ten.py local --run /tmp/mars-ten-new --resume --rescore /tmp/mars-ten-review
(cd experiments && python3 -m unittest test_mars_ten)
```

首条会产生真实模型费用。新目录由命令创建，已有目录须为空。服务只监听回环，启动与关闭由命令负责。默认三题并行，每题写者与读者顺序执行，十个独立空间，19 次写会话、10 次读会话及一次无工具探活。原生 Pi 凭据由本机客户端自行管理。禁用会话保存、默认工具、默认扩展和自动采集。项目扩展使用绝对路径，LEDGER_DATA、LEDGER_URL 和 LEDGER_SPACE 仅指向新测试库。只读者只收到问题、查读要求和该空间的工具，扩展可能注入本空间上下文。两个进程共用模型，不能证明不同平台身份。

查看 report/index.html、summary.json 和逐题 JSON。网页在 Chromium 1440、390 两种视口刷新，核对可见标题和正文。版本、来源及消息指针取自同次详情响应。关服后回环链接失效，保留截图与数据。不要上传运行根目录，其中有本地访问文件及原始工具结果。只在合成环境运行，分发 report 前复查自由文本和原图。报告不采集登录态、命令行错误流、思维链或完整参数。若终端强制退出，确认先前启动的隔离服务已退出再续跑。

- 退出 0 表示规则通过，1 表示已运行且有失败，2 表示未验或不完整，3 表示关窗或复查证据未核完。未运行不能按通过计。
- 题单 SHA-256 在 summary 中。答案按关键词、先后与引用核对，仍需复审语义。首段与末答前的事件数在 answers 中；进度也计为文字。空搜索是成功调用，非空也只代表返回结果。网页、实写、查读、额外写入和当前值单独判。08 要求草案和正式决议都保留原版。输入、正文和答复的常见周期、一次性、工作日及时间区按规则分列；没有限定周期的星期几不能推定为每周。规则可能漏掉同义词或误判引述。
- 文件锁禁止同期写入。已落盘的模型回合不会重发。若仅有 pending，写入结果不确定，保留并报未验；不得删除标记重发。页面中断可由本机续跑重新读取。已评分逐题结果不重写。另用 --rescore 只读取原始本机回执和截图，在新目录重算，不能充当另一次实测。

## 预发

```sh
python3 experiments/mars_ten.py staging --run /tmp/qa-new --config /approved/roles.json
python3 experiments/mars_ten.py staging --run /tmp/qa-new --config /approved/roles.json --resume --close-only
```

缺正式入口时不传配置，退出 2，十题 not_run。--resume 先处理未关窗批次，--close-only 不派发模型。配置由获准的部署方提供。它只能描述专用隔离环境和已安装的可信角色进程，禁止把凭据放进文件。示意值不能运行。

```json
{
 "environment":"staging","approved_synthetic_only":true,
 "origin":"https://qa.invalid","commit":"<40位实际部署提交>","app":"<已装App>",
 "workspace":"<专用工作区>","deployment":"/run/mars-test/live.json",
 "web_build":"<获准的 Web 构建号>","image_digest":"sha256:<64位镜像摘要>",
 "roles":{
   "writer":{"id":"<A>","model":"<模型>","launcher":"/approved/writer"},
   "reader":{"id":"<B>","model":"<模型>","launcher":"/approved/reader"},
   "observer":{"id":"<临时观察Agent>","launcher":"/approved/observer"},
   "reviewer":{"id":"<登录复查用户>","launcher":"/approved/reviewer"}
 }
}
```

**外部依赖** 需要部署侧按正式身份提供四个角色入口。MARS 命令不能代登录、生成平台授权或把本机 Pi 充当 CoForge Agent。启动器为绝对路径可执行文件，每次接收一条 stdin JSON，stdout 仅返回一条 JSON。它必须由部署方绑定真实运行时和固定 App，并从真实执行环境取得身份、版本和回执。入口只能收到其操作需要的题面，不能访问 QA 目录。报告信任这些进程，无法鉴别伪造的执行器。

部署步骤见 [QA_ROLES.md](QA_ROLES.md)。请求均含 op、origin、app、identity、commit。响应均含 identity、environment、origin、commit、status，执行器退出 0 表示回执已取得。禁止返回签名、令牌、Cookie、个人数据。进程异常、权限拒绝与缺证分开处理。

- preflight 先核独立部署证明，含实际镜像、revision、Web 构建号、健康、有效期和四个独立主体的明确授权与就绪状态。各角色回执须与同一份部署证明一致。详见 QA_ROLES.md。另要求 isolated 为真，A/B 验证 model_ready、model、actions，观察者核 qa.page，复查用户核 normal_login。模型须在启用前验证可用。
- action 携带 name、data、idempotency_key。专用角色内可调用 ten_stage.app_invoke，执行 coforge app invoke 的 --data-file - --json 路径。在校验角色、App 和部署后为其返回值附真实环境信息。结果使用 status 和 result；令牌不可用或审批未完成不能算已撤权。
- turn 携带 prompt、fresh、tools、fixed 和 request_id。宿主每次开空会话，调用模型，只暴露指定工具；适配器在分发前强制固定空间或批次、记录键及修订条件。写操作以 request_id 为幂等键，模型决定正文、标题及理由，严禁预填答案。返回 fresh、session、request_id、model、answer 和 events。answer 为若干 [当时完成调用数, 可见文字]。events 每项含 action、input、status、result，写操作另含 idempotency_key。成功结果取自 App 返回。B 只有 memory.search/read。
- browser 携带 url。用角色自己的已授权浏览器环境刷新，ten_browser.cjs 的 observe(page,url) 提供 DOM 读取。观察页需要正式支持的签名 HTML 入口。不可把 CLI 的 JSON 或截图当作网页。复查用户须普通登录，额外提供 normal_login。返回 url、refreshed、readonly、status、rows，行含 id、version、space、title、body、source。页面拒绝不能返回正文。
- 一题一批，qa.start 后先核空观察页。qa.publish 的 key 固定为 A1、A2 等，同条更正或撤回沿用 A1。按 qa.status.audit 对齐真实操作。成功关窗保留有效结果，其他情形带 discard。qa.close 后查状态和零授权，用本批合成探针核原写、搜索、原读、观察 JSON 和旧 HTML 被拒。登录复查页 /coforge/qa/results?batch=… 仅可见正常关闭的有效条目。撤回、失败或退回正文不得出现在保留页。检查不全报 3，先复核 -close.json 并按原配置恢复。未完成的已关窗批次不能重新开放，后续另建新批。

## 人工查看预发结果

部署配置见 [QA 安装和查看说明](../deploy/staging/qa.md)。人工查看者用本人账号在相同工作区登录，再打开 summary.json 的 review_url 或报告首页的“登录查看十题结果”。只分享这一条 MARS 链接。运行目录和评分报告可能包含失败题内容。

新预发题单按轮次和题号生成固定批次。续跑保留原清单，旧随机批次仍走单题链接。全轮尚未开批时没有服务端汇总。开批后未运行的槽位显示未验。未通过的题只显示固定分类，已关窗仅表示服务端正常结束。答案是否正确须查独立评分。复查用户和人工查看者都不能通过结果页操作批次。
