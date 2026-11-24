# TradingAgents-Astock

## 项目概述
基于 [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents)（65K Stars）的 A 股深度特化 fork。多 Agent 投研框架，7 个 Analyst 角色通过 Bull/Bear 辩论 + 三方风险辩论生成投资报告。

- **仓库**: https://github.com/simonlin1212/TradingAgents-astock
- **协议**: Apache 2.0
- **Python**: >=3.10
- **当前版本**: 0.5.22（2026-10-31）
  ⚠️ 改版本号时**三处要一起改**：`pyproject.toml` / `CHANGELOG.md` / 这一行。漏了这行会让后续 agent 和发版流程读到旧版本（`tests/test_version_consistency.py` 会拦）。

## 架构

### 数据层（v0.2.5 全部直连 HTTP，零第三方数据库依赖）
| 来源 | 协议 | 数据 |
|------|------|------|
| mootdx | TCP 7709 | OHLCV K线、财务快照、F10 文本 |
| 腾讯财经 | HTTP (qt.gtimg.cn) | PE/PB/市值/换手率 |
| 东方财富 datacenter | HTTP (datacenter-web) | 龙虎榜、限售解禁、板块行情 |
| 东方财富 push2/push2his | HTTP (push2.eastmoney) | 实时行情、个股信息、板块列表、资金流(分钟+日级) |
| 东方财富 np-weblist | HTTP | 滚动新闻 |
| 新浪财经 | HTTP (money.finance.sina) | K线历史、财报三表 |
| 同花顺 10jqka | HTTP | EPS 一致预期、热股题材 |
| 财联社 cls.cn | HTTP | 全球财经快讯 |
| 百度股市通 | HTTP (gushitong.baidu) | 概念板块归属（资金流已迁移至东财push2） |

### Agent 角色（7 个）
原版 4 个（市场/情绪/新闻/基本面）+ A 股特化 3 个（政策分析师/游资追踪/解禁监控）

### 关键路径
- `tradingagents/dataflows/a_stock.py` — A 股数据 vendor，所有数据获取入口
- `tradingagents/dataflows/utils.py` — `safe_ticker_component` 路径安全校验 + 中文 ticker 自动解析
- `tradingagents/agents/` — 7 个 Analyst + Bull/Bear 辩论逻辑
- `web/` — Streamlit Web UI
- `cli/` — CLI 入口

### 中文股票名解析链路
用户/LLM 输入 → `safe_ticker_component` 检测中文 → `resolve_ticker()` → `_build_name_code_map()`（mootdx 全市场映射，缓存）→ 返回 6 位代码

## 已知问题与注意事项

### 依赖冲突（v0.2.6 已缓解）
mootdx 钉死 `httpx>=0.25,<0.26`，与 langchain-google-genai 所需的 `httpx>=0.28.1` **结构性冲突**（该区间内每个 google-genai 版本都要 0.28.1，无解）。

**v0.3.1 起 `[google]` extra 已移除**（#87）：uv 构建覆盖所有 extra 的 universal lock，extra 存在就让**所有人**的 `uv sync` 失败。留空更糟（`pip install .[google]` 静默装空）。需要 Gemini 时显式装 `pip install --no-deps "langchain-google-genai>=4.0.0"` + `pip install "google-genai>=1.53.0" "httpx>=0.28.1"`；`google_client.py` 导入失败会打印这两条命令。⚠️ 新增依赖后务必跑 `uv lock --dry-run` 验证——**pip 能装通不代表 uv 能锁**。

### akshare 已移除（v0.2.5）
v0.2.5 起完全移除 akshare 依赖，所有数据通过直连 HTTP API 获取。

### 百度 PAE 资金流接口已下线（v0.2.7 已修复）
`fundsortlist` 和 `fundflow` 两个接口返回空（2026-05-19 确认）。v0.2.7 已替换为东财 push2 资金流 API。同时修复了 `RPT_ORGANIZATION_BUSSINESS`（改用席位筛选机构）和东财全球资讯 `req_trace` 参数。

### 东财接口防封限流（v0.2.11 新增，移植自 a-stock-data v3.2）
`a_stock.py` 里所有指向 `eastmoney.com` 的请求（push2 / push2his / datacenter-web / search-api / np-weblist 共 7 个调用点）统一走节流入口 `_em_get()`：模块级时间戳串行限流（默认间隔 `EM_MIN_INTERVAL=1.0s`，可用同名环境变量覆盖）+ 0.1~0.5s 随机抖动 + 复用 `requests.Session`（Keep-Alive）+ 默认 UA。多 Agent 跑批量分析不再触发东财临时封 IP。**仅东财限流**——mootdx(TCP) / 腾讯 / 新浪 / 同花顺 / 财联社 / 百度 等非东财源不受影响。批量场景可设 `EM_MIN_INTERVAL=1.5~2` 进一步降速。新增东财端点时务必走 `_em_get` 而非裸 `requests.get`。`_em_get` 遇 `ConnectionError`（复用的 Keep-Alive 连接被东财静默关闭）会间隔后重试一次，读超时不重试（本地 fork，2026-11-13）。

**HTTP 日 K（本地 fork，2026-11-13）**：`_sina_kline_fallback` = 新浪（失败重试一次）→ 腾讯日 K。腾讯成交量**科创板是股、其余是手**，
换算在 `_tencent_volume_multiplier`，别改成统一 ×100（`tests/test_kline_fallback.py` 把关）。

**资金流 / 股东数据备用源（本地 fork，2026-11-13）**：`get_fund_flow` 历史段东财**出错**才改用新浪（空数据不切换，否则复盘早期日期会错误地换源）；
新浪与东财大小单口径不同，**不能混用或相互比较**。`get_insider_transactions` 通达信失败时改用 `_em_shareholder_summary`（东财数据中心四张报表）。
两处测试都要打桩 `_em_get` / `_eastmoney_datacenter` / `_requests.get`，否则会真的联网（`tests/test_flow_holder_fallback.py`）。

### 未来函数防护（v0.5.1 新增，改数据层必读）
历史日期上跑分析时，数据层**不得**把"今天"的数据当成分析日当天的事实——报告里完全
看不出来，属于静默失败。`a_stock.py` 提供 `_is_historical(curr_date)` 与
`_snapshot_notice()` 两个共用工具：能做时点截断的就截断（如 `get_fund_flow` 按
curr_date 过滤历史行、复盘时整段不取实时分钟数据）；数据源根本没有历史时点值的
（腾讯实时估值、同花顺当前一致预期）就在正文顶部**明确告警**并指示模型不得当作当天
事实。**新增任何收 `curr_date` 的接口，必须处理这两种情况之一，不能收了不用。**

财报三表（v0.5.21）按「已公布」截断，不按报告期，都是严格早于分析日：新浪公告日早于分析日；
或入库时间 `update_time`（转北京时间）早于分析日当天；或两个日期都晚于报告期一年以上 / 缺失
（原始日期已丢）时，才按法定披露截止日（`_report_deadline`）判断；同一入库时间被 3 期及以上
共用、且在 2020-03-13（`_SINA_BATCH_IMPORT_DAY`，新浪全市场批量入库）的只能放行、不算原始日期——
别的日期多期共用可能是逾期公司补发，**别放宽成不限日期**。⚠️ **别改成只按公告日筛**——
公告日会被次年同期报表、下一期报表的对比数改写成更晚的日期，回看时会把早已公布的财报整批丢掉。
⚠️ **也别退回「截止日或公告日」**——逾期披露的公司（300630 的 2023 年报 2024-07-05 才发）截止日
一过就提前露出来。两个日期列只在内部用，不放进返回表；三张表工具的 `curr_date` 是必填。

### 非 A 股代码防护（v0.5.3 新增，v0.5.5 补全）
`_normalize_ticker()` 会拒绝港股（4~5 位数字 / `.HK`）与美股代码。**新增任何 vendor
方法都必须走它，不要直接调 `safe_ticker_component`**——后者只做路径安全校验，不认市场。
mootdx/腾讯/东财对不存在的代码常返回空值或僵尸报价而非报错，绕过就等于让模型拿别的
市场的数据写报告。

⚠️ v0.5.3 曾声称"一个卡点覆盖 15 个接口"，**实际漏了 3 个**（龙虎榜/解禁/行业对比直接
调了 `safe_ticker_component`），拿 `00700` 调用会返回"近30日未上龙虎榜"这种看起来完全
正常的报告。v0.5.5 补全。**改完这类防护要枚举所有 vendor 逐个实测，别从设计推断覆盖面。**

### 截断告警要覆盖每种 provider 形状（v0.5.5）
`warn_if_truncated` 必须认全四种：Anthropic `stop_reason=max_tokens`、OpenAI 兼容
`finish_reason=length`、Gemini `finish_reason=MAX_TOKENS`（大写）、**OpenAI Responses
API `status=incomplete` + `incomplete_details.reason=max_output_tokens`**。最后一种最
要紧——`openai` 是默认 provider 且走 Responses API，v0.5.1 漏掉它导致这个告警在默认
配置下一次都不会触发。新增 provider 时必须补对应形状 + 一个会触发的样本测试。

### 分角色模型 role_llms（v0.5.0 新增）
可选，默认空表＝完全维持 quick/deep 两档原行为。合法角色名在 `graph/setup.py` 的
`ROLE_KEYS`；`GraphSetup.llm_for(role)` 是取模型的唯一入口。**新增 agent 节点时用
`self.llm_for("<角色名>")`，别直接引用 `self.quick_thinking_llm`**，否则该角色无法被
单独配置。

### 决策绩效统计（v0.5.2 新增）
`tradingagents performance` 读记忆日志里已结算的决策算指标，零 LLM 调用。
**改 `TradingMemoryLog` 的标签格式会直接打断它**（依赖 `[日期 | 代码 | 评级 | raw |
alpha | holding]` 结构，且 holding 带 `d` 后缀）。

⚠️ **指标命名即口径**：`direction_accuracy`（方向正确率）是唯一衡量判断准不准的——
看多要跑赢、看空要跑输才算对，Hold 不计入。`up_rate` / `outperform_rate` 只描述标的
怎么走，**与判断对错无关**。v0.5.2 曾把前者叫"胜率"，导致给 Sell 之后股价下跌（判断
正确）被记成失败，v0.5.5 改正。

### 模型兼容性
deepseek-v4-flash 等模型在 tool call 时可能返回中文股票名而非 6 位代码。`safe_ticker_component` 已加兜底自动转码，但不同模型表现仍有差异。

### 测试
**干净 clone（`pip install -e .` 不带 `[agentsdk]`）跑 `pytest tests/` 应当是
1303 passed / 14 skipped / **0 failed**（2026-11-23 本地 fork 实测，含家庭版 692 个，Python 3.12；上游 v0.5.21 为 562 passed；跳过的都是没装的可选依赖 claude-agent-sdk / langchain-google-genai）。出现 failed 就是真回归。**
需要可选依赖的用例用 `requires_sdk` 标记跳过——⚠️ **占位类型绝不要用 `Exception`
基类**：`ClaudeSDKError` 曾被占位成 `Exception`，进 `_FALLBACK_ERRORS` 后让"订阅凭据
失效不得降级到计费 provider"这条护栏彻底失效（v0.5.4 修）。

### CLI 必须保住裸跑（v0.5.9 血的教训）
`cli/main.py` 里的 `@app.callback(invoke_without_command=True)` **不能删**。Typer 只
注册一个命令时是"单命令模式"，裸跑 `tradingagents` 等于跑那个命令；一旦注册第二个
子命令就切换成"命令组模式"，裸跑直接报 `Missing command` 退出——而 README 和所有文档
写的都是裸跑，等于**每个现有用户升级后第一条命令就失败**。加子命令时务必先跑
`tests/test_cli_default_command.py`。

### 评级边界规则：改之前先跑整张矩阵（v0.5.12）
`rating.py` 里「中文标签 + 英文评级词」的边界判据是
**「后面不能延续成更长的词」**（`(?![A-Za-z0-9_-])`），不是"枚举允许的标点"。
这条规则前后被修了三轮才收敛——每轮都是往白名单加字符、每轮都漏：
无边界→`Buyer interest`判 Buy；`(?![A-Za-z])`→`Sell-off`判 Sell；枚举收尾标点
→`Buy（基于风险收益比）`**反被判成 Hold**。

⚠️ **动这条规则必须整张跑 `test_rating_value_boundary_matrix`（22 例）**，
只补自己想到的一两个用例正是前三轮反复的成因。误判会静默改写决策评级，
一路污染记忆日志与绩效统计。

### 探测 mootdx 不能覆写用户配置（v0.5.10，v0.5.12 重构）
`StdQuotes.__init__` 里有 `config.set('BESTIP', {'HQ': self.server})`——**每建一次带
`server` 的 client 都会持久化写进 mootdx 配置文件**。逐台探测会把用户原本配好的服务器
一路覆写，最后留下一台死的，还会连累同机其它用 mootdx 的程序。

用 `with _preserve_mootdx_bestip() as keep:` 包住探测：选出可用服务器时调 `keep()`
表示"这次覆写是想要的"，其余每条退出路径（**含异常**）自动还原。
⚠️ **别改回手动调还原函数**——那样再加一条提前返回就会漏掉一处，而漏掉的后果是
静默给用户留下一台死服务器。另外快照**必须在 `config.setup()` 之后**取，否则拿到的是
模块默认空值，"还原"反而把用户真实配置抹成空。

### 订阅主路径的超时：`_run_query` 是唯一入口（v0.5.20）

`claude_agent_sdk` 不走 LangChain，`llm_timeout` 罩不到它，所以超时在
`claude_agent_sdk_client.py` 里自己实现。**新增任何驱动 SDK 的调用路径，都要走
`self._run_query(...)`，不要直接 `_run_async(self._query(...))`** —— 后者没有超时，
等于给订阅路径重开「进程活着、零输出、永不返回」那个洞。

预算 = `llm_timeout × 本次允许的模型轮数`（`_timeout_for`）。⚠️ **别改成整段固定
`llm_timeout`**：Agent SDK 把整个工具循环跑在**一次** `.invoke()` 里（最多
`_TOOL_MAX_TURNS` 轮），150 秒套上去会让分析师几乎每次都超时并降级到按 token 计费的
provider —— 正是启用订阅要避免的事。`_timeout_for` 收的轮数必须和 `_build_options`
里设的 `max_turns` 是同一个值。

超时抛 `_SDKTimeout`，在 `_FALLBACK_ERRORS` 里（认证失败仍然不在，见该元组注释）。

### 待处理 PR
- PR #18（hejingchi）：start_date 功能 + 主题切换 + Windows 字体。不建议直接 merge（与 v0.2.6 冲突），start_date 功能值得后续自行实现。

## 家庭版 family_app（本地二次开发）

多用户版本，**产品名「多空研究台」**（2026-11-23 由「家投研 AI」改名），定位是**邀请制的专业投研工具**，面向有经验的个人投资者；说明见 `docs/USER_GUIDE.md`（首页 `README.md` 是项目介绍），设计审查见 `docs/family_app/PHASE1_REVIEW.md`。
页面文字与 AI 提示词面向专业读者，**别再写「家人 / 家庭 / 通俗」类说法**（`test_no_family_wording_or_blessings_left` 把关）；内部的 `family_app` 包名与 `FAMILY_*` 环境变量保持不变。**不做公开注册、不做收费**：对公众提供评级 / 选股可能涉及证券投资咨询资质，转向前先找律师。
入口 `python -m family_app`（带上 toolbarMode / showErrorDetails 等启动参数，默认 8502），与原版 `web/`（8501）并存。
实际跑的是 `family_app/ui/asgi.py`（`st.App`：页面 `ui/app.py` + 保持登录的 `/family-auth/*` 接口），测试仍直接跑 `app.py`。
**只通过公开接口调用原项目**（`TradingAgentsGraph.prepare_graph_run / graph.stream /
finalize_graph_run`、`web.progress.ProgressTracker`），新功能放 `family_app/`，别改原项目核心。

改 family_app 前必读：
- **用户隔离在仓储层**：`family_app/database/repositories.py` 里持仓/自选股/报告/风险设置的
  每个函数都要求 `user_id` 并按它过滤；越权与不存在返回同一个 `NotFound`。新增数据表照此办理，
  UI 不直接写查询。`user_id` 只能来自登录会话。
- **金额用 `Decimal`，存 `DecimalString`**（SQLite 的 Numeric 实为浮点）。持仓/风险计算是纯函数，
  测试预期值手算成字面量，别用被测代码反推。
- **价格必须带来源 + 行情时间 + 状态**（`family_app/market/quotes.py`）。宁可标「可能已过期」，
  不把旧价格说成实时；取不到就是 `None`，不能当 0。
- **研究结果原样入库**：不要调用 `web/stock_display.normalize_report_state_mentions`（它曾把从
  LLM 正文猜出的「短期动量转弱」当股票名写回报告）。原项目落盘状态不含 `data_quality_summary`，
  family_app 另存在 meta 里。
- **研究串行**：`dataflows/config.py` 的配置是进程级全局变量，并发研究会互相覆盖；
  `ResearchRunner` 只有一个 worker，别改成线程池。每人的 `results_dir` / `memory_log_path` 分开，
  断点续跑关闭（原断点按股票+日期区分，多人会串）。
- **页面出错不暴露细节**：页面函数套 `safe_page`；`app.py` 里强制
  `client.showErrorDetails = "none"`（旧写法 `false` 在新版 Streamlit 仍显示堆栈）。
  `safe_page` 必须放行 st.stop / st.rerun 的控制流异常。
- **日期一律北京时间**（`family_app/market/session.py`），主机在海外时本地日期会差一天。
- **中文名先问腾讯**（`family_app/ui/components.resolve_stock_input`）：通达信不可达时原项目
  的 `resolve_ticker` 要探测十几台服务器，实测约 158 秒，页面会像卡死。
- `ProgressTracker.elapsed` 是属性不是方法（曾因此让进度页崩溃）。
- **评级和英文小标题只在显示时译成中文**（`family_app/research/terms.localize`），数据库保存引擎原文；
  别去改 `agents/schemas.py` 的 `render_*` 输出——评级解析、记忆日志、绩效统计都依赖英文格式。
  评级词替换的边界规则与 `rating.py` 一致（不能把 Sell-off、Buyer 误换），改动时跑 `test_family_terms.py`。
- **登录防护别退化**（`family_app/auth/service.py`）：失败计数必须用 `UPDATE ... SET n = n + 1 RETURNING`
  原子更新（审查复现过并发绕过锁定）；`authenticate` 整体在 `_login_slots` 并发名额内；不存在的用户名
  要和真实用户名给出完全相同的提示。并发测试要人为放慢 `verify_password`，否则测不出竞争。
- **会花钱的操作先过配额**（`family_app/quotas.py`）：新增任何调用模型的入口都要先 `quotas.consume`，
  长度等校验要在调用模型**之前**做。
- **部署**：`Dockerfile.family` + `docker-compose.family.yml` + `deploy/Caddyfile`，说明见
  `docs/family_app/DEPLOY.md`。`.dockerignore` 必须排除 `family_data` 与 `*.db`（有测试把关）；
  网站容器只绑定 127.0.0.1，外网只经 Caddy。审查记录见 `docs/family_app/SECURITY_REVIEW.md`。

- **DeepSeek 提速开关**：引擎配置 `deepseek_quick_thinking` / `deepseek_deep_thinking`（`trading_graph._deepseek_thinking_kwargs`，
  默认 None = 原行为），家庭版用 `FAMILY_DEEPSEEK_*_THINKING` 设置；`FAMILY_SKIP_MOOTDX=1` 让研究跳过通达信探测
  （`runner.skip_mootdx_probe` → `a_stock.disable_mootdx(reason)`；停用与 5 分钟负缓存分开，`reset_mootdx_client` 不会清掉它，报错写明是按配置停用、缺哪些数据）。关闭思考后结构化输出仍不发
  `tool_choice`（能力表按模型名判断），实测正常；换模型要重跑 `family_benchmark.py probe --thinking disabled`。

- **取消研究**（`ResearchRunner.cancel`）：靠 `_cancel_check` 回调（`raise_error=True`，模型 / 工具调用前检查）和
  流式循环里的检查两处生效；工具节点会把工具里的异常转成文字交回模型，所以只查工具不够。取消后引擎抛出的任何异常都按取消处理。
  进度页按钮在 `st.fragment` 里，**别用 `st.rerun(scope="fragment")`**——整页运行时调用会直接报错（AppTest 复现过）。

- **Caddy 挂的是整个 `deploy/` 目录**（别改回单文件挂载：绑 inode，部署换文件后 Caddy 读旧配置）。备用 IP 入口在
  `deploy/sites/ip-entry.caddy`，由 compose 生成的 `FAMILY_IP_IMPORT` / `FAMILY_IP_GLOBAL` 决定是否导入；
  ⚠️ Caddyfile 里别用 `{$VAR:默认值}` 处理可能为空的变量——compose 总把它设成空串，Caddy 对空串不用默认值。
  `test_family_deploy.py` 有把关。证书检查：`python -m family_app.ops.certcheck`。

- **保持登录**（`family_app/auth/remember.py`、`ui/auth_routes.py`）：长期令牌**只能由服务端接口写进 HttpOnly Cookie**，
  别改成用 `st.html` 脚本写 Cookie 或 localStorage（页面脚本能读到 = 模型输出里混进的脚本能偷走）。页面只拿一次性交接码。
  数据库只存 SHA-256；令牌的 `created_at` 必须是输密码那一刻，改密 / 停用后才会经 `AuthService.resume` 自动失效。
  别在测试里 import `ui/asgi.py`：构造 `st.App` 会固定进程级脚本目录。

- **每日关注**（`family_app/picks/`）：规则筛选，**不调用模型**（要加 AI 解读得先过 `quotas.consume`）。候选范围全家共用、
  后台线程刷新（`PicksService.ensure_fresh` 不阻塞页面）；打分是纯函数，测试预期值手算。只给「研究候选」，不出现买入 / 卖出 / 目标价。
  `Stock.industry` 是东财估值表的 `BOARD_NAME`（如「白酒Ⅱ」，页面经 `industry_label` 去掉「Ⅱ」显示，存储和筛选用原名），风险的行业是 EM2016 一级行业，**两套别混用**——
  按行业上限剔除时经 `IndustryService` 查一级行业。`Services.picks` 默认 None（测试夹具不联网）。

- **投资大师视角**（`family_app/masters/`）：原则对照，**不是角色扮演**。🔢 条目只能由 `quant.py` 计算，别交给模型；
  模型输出一律经 `judge.parse_reply` 校验（只认既定 key 与四个状态词，含买卖指令 / 目标价 / 第一人称冒充的整句隐藏），
  显示时 `style.esc`。新增条目要同时改 `principles.py` 与 `quant.RULES`（`test_principles_match_approved_list` 把关）。
  生成在后台线程（`MastersService.start` 先 `quotas.consume`），页面用 `st.fragment(run_every=3)` 轮询，里面只用 `st.rerun()`（整页）。

- **选股器**（`family_app/screener/`）：打分必须复用 `picks.scoring.percentiles`（别另写排名，口径会和每日关注不一致）。
  策略 JSON 一律经 `build_strategy` 校验后才执行或保存（因子名白名单，防止用 `getattr` 读到任意属性）。
  载入策略靠 `VERSION_KEY` 换一组控件 key，控件才会显示载入的值。

- **图表**（`family_app/charts/`）：画图是纯函数（`figures.py`），取数在 `data.py`，页面缓存在 `ui/views/charts_view.py`。
  配色结论写在 `figures.py` 文件头：**别给均线用橙色**、K 线方向色与均线色比例尺必须 independent、阳线空心是色弱的第二编码。
  要铺满宽度只能用单图 `width="container"`（上下拼接的子图不会变宽），所以 K 线与成交量是两张图。

- **AI 准确率**（`family_app/track/`）：统计口径**复用** `tradingagents.performance`（别另写一套方向正确率），
  价格必须是前复权（`prices.fetch_closes` 默认 `qfq`），当天 15:30 前的日 K 不能当收盘。全平台汇总只读 `repo.platform_outcomes`
  （只有评级、模式、收益），页面不显示别人的股票；跨用户读取只在 `list_decisions_for_settlement` 里给后台结算用。

- **研究模式**（`family_app/research/modes.py`）：简单 = 4 位分析师 + 快速模型决策，深度 = 7 位 + 深度模型。
  分析师名单经配置键 `family_selected_analysts` 交给 `default_engine_factory`，由它转成 `selected_analysts`；
  自定义 `engine_factory` 时要照样取出，别把这个键传进引擎配置。旧报告没有 `meta.mode`，一律按深度显示。

### 测试基线（含家庭版）
干净环境 `pytest tests/`：**0 failed** 才算正常。家庭版测试在 `tests/family_app/`，全部模拟，
不联网、不耗 LLM 额度；页面用 Streamlit `AppTest` 驱动。

## 仓库整理（2026-11-24）
首页 `README.md` 是多空研究台的项目介绍；上游原始说明移到 `docs/upstream/README.md`，使用手册是 `docs/USER_GUIDE.md`。
已移除上游的 `issues/`、`DEV_LOG.md`、`README_en.md`、`assets/`、`examples/` 和根目录试验脚本（Git 历史里可找回）。`LICENSE` / `NOTICE` / `CHANGES_FROM_UPSTREAM.md` 是 Apache 2.0 的归属要求，**不能删**。`.claude/` 不进仓库。

## 开发规范
- 改动前先跑 `python -m pytest tests/ -v` 确保不破坏现有测试
- `safe_ticker_component` 是安全边界，任何绕过路径校验的改动必须慎重评估
- 数据层新增接口遵循 `tradingagents/dataflows/interface.py` 的 vendor 路由模式
- Web UI 改动在 `web/` 目录，用 `streamlit run web/launch.py` 本地测试

## 相关项目
- [a-stock-data](https://github.com/simonlin1212/a-stock-data) — A 股 MCP 数据服务（Claude Code 用的 skill）
- 上游 [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents) — 原版框架
