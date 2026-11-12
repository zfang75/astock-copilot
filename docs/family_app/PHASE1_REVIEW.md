# Family A-Share Copilot · Phase 1 技术审查

> 审查对象：TradingAgents-astock v0.5.22（本地副本，未修改核心代码）
> 审查日期：2026-11-11（北京时间 2026-11-12）
> 结论均来自实际代码阅读与本机实测，标注「实测」的条目在本机跑过。

---

## 0. 当前状态（Phase 2 进度）

| 项目 | 状态 |
|---|---|
| Python 环境 | `.venv`，Python 3.12.15，uv 创建，`pip install -e .` |
| 测试基线 | 567 passed / 14 skipped / 0 failed（实测，已修复 3 个时区相关测试） |
| 模型 API | OpenAI，key 在 `.env`，已验证可访问 gpt-5.4 / gpt-5.4-mini |
| 原版 Streamlit | `streamlit run web/app.py`，端口 8501，已启动 |
| 真实 A 股研究 | 600519，交易日 2026-11-11，12 个阶段全部完成，约 4 分钟（实测） |
| 数据源连通性 | 腾讯 / 新浪 / 东财 / 同花顺可用；百度时好时坏（风控）；mootdx 通达信 TCP 7709 握手全部被拒（实测） |

---

## 1. 原项目架构

### 1.1 目录与职责

| 目录 / 文件 | 职责 |
|---|---|
| `tradingagents/graph/trading_graph.py` | `TradingAgentsGraph`：总入口。建 LLM 客户端、工具节点、编译 LangGraph、执行、落盘 |
| `tradingagents/graph/setup.py` | `GraphSetup.setup_graph()`：定义节点与边；`ROLE_KEYS` 列出可单独配模型的 16 个角色 |
| `tradingagents/graph/conditional_logic.py` | 工具调用循环、辩论轮数的条件边 |
| `tradingagents/graph/propagation.py` | 初始 state 与 graph 调用参数 |
| `tradingagents/graph/checkpointer.py` | 按 ticker 的 SQLite 断点续跑 |
| `tradingagents/agents/analysts/` | 7 个分析师 |
| `tradingagents/agents/researchers/` | 多头 / 空头研究员 |
| `tradingagents/agents/managers/` | 研究经理、投资组合经理（最终决策） |
| `tradingagents/agents/risk_mgmt/` | 激进 / 中性 / 保守三方风控辩论 |
| `tradingagents/agents/trader/` | 交易员 |
| `tradingagents/agents/quality_gate.py` | 质量门控：硬检查 + LLM 复核各分析师报告 |
| `tradingagents/agents/utils/rating.py` | 从最终决策文本确定性解析 5 档评级（无 LLM） |
| `tradingagents/agents/utils/memory.py` | `TradingMemoryLog`：决策记忆，下次分析注入 `past_context` |
| `tradingagents/dataflows/a_stock.py` | A 股数据层，约 2600 行，全部数据工具 |
| `tradingagents/dataflows/interface.py` | vendor 路由 |
| `tradingagents/dataflows/missing_data.py` | 缺失数据任务登记与补数 |
| `tradingagents/llm_clients/` | 多 provider 工厂（OpenAI、Anthropic、DeepSeek、Qwen 等） |
| `tradingagents/performance.py` | 决策绩效统计 |
| `web/` | 原版 Streamlit 单页应用 |
| `cli/main.py` | Typer CLI：`tradingagents analyze` / `performance` |

### 1.2 LangGraph 工作流

`StateGraph(AgentState)`，状态定义在 `agents/utils/agent_states.py`。执行顺序是线性串行：

```
START
  → 7 个分析师依次执行（每个：Analyst ⇄ tools_x 工具循环 → Msg Clear）
      市场技术 → 情绪 → 新闻 → 基本面 → 政策 → 游资 → 解禁
  → Quality Gate（数据质量门控）
  → Bull ⇄ Bear 辩论（max_debate_rounds 轮）→ Research Manager（深度模型）
  → Trader
  → Aggressive → Conservative → Neutral 风控辩论（max_risk_discuss_rounds 轮）
  → Portfolio Manager（深度模型，结构化输出）
END
```

- 深度模型只用于 `research_manager` 和 `portfolio_manager`，其余用快速模型。
- 最终输出 `final_trade_decision`，含 `**Rating**: X`，5 档：Buy / Overweight / Hold / Underweight / Sell。

### 1.3 Agent 清单

| 阶段 | Agent | 产出字段 |
|---|---|---|
| 分析 | 市场技术分析师 | `market_report` |
| 分析 | 情绪分析师 | `sentiment_report` |
| 分析 | 新闻分析师 | `news_report` |
| 分析 | 基本面分析师 | `fundamentals_report` |
| 分析 | 政策分析师（A 股特化） | `policy_report` |
| 分析 | 游资追踪（A 股特化） | `hot_money_report` |
| 分析 | 解禁监控（A 股特化） | `lockup_report` |
| 质检 | 质量门控 | `data_quality_summary` |
| 辩论 | 多头 / 空头研究员 + 研究经理 | `investment_debate_state`、`investment_plan` |
| 执行 | 交易员 | `trader_investment_plan` |
| 风控 | 激进 / 中性 / 保守 + 投资组合经理 | `risk_debate_state`、`final_trade_decision` |

### 1.4 数据来源（实测连通性）

| 来源 | 用途 | 本机网络 |
|---|---|---|
| mootdx 通达信 TCP 7709 | K 线、财务快照、F10、全市场名称表 | ❌ 握手被拒，回退新浪 |
| 腾讯 qt.gtimg.cn | 实时报价、PE/PB/市值，批量，带北京时间戳（字段 30） | ✅ |
| 新浪 | K 线（回退）、财报三表 | ✅ |
| 东财 push2 / datacenter / np-weblist | 资金流、龙虎榜、解禁、板块、新闻 | ⚠️ 新闻可用；资金流和 push2 个股信息偶发断连或超时 |
| 同花顺 | EPS 一致预期 | ✅ |
| 百度股市通 | 申万一级 / 二级行业、概念板块 | ⚠️ 第一次可用，之后连续 403 风控拦截（对 Python requests 的 TLS 指纹） |
| 东财 F10 公司资料 | EM2016 三级行业，可批量 | ✅（5 只约 0.7 秒） |

### 1.5 如何触发一次完整研究

最小调用（`main.py` 同款）：

```python
from tradingagents.graph.trading_graph import TradingAgentsGraph
ta = TradingAgentsGraph(config={"output_language": "Chinese"})
final_state, rating = ta.propagate("600519", "2026-11-11")
```

`propagate()` = `prepare_graph_run()` → `graph.invoke/stream()` → `finalize_graph_run()`。
`finalize_graph_run()` 会写 JSON、写记忆日志、清断点，并返回评级。

### 1.6 原版 Streamlit 如何调用 Agent

1. `web/app.py` 的 `_build_config()` 从 `session_state` 组装 config（provider、模型、辩论 1 轮、开启断点、中文输出）。
2. `web/runner.py` 的 `run_analysis_in_thread()` 起一个 daemon 线程。
3. 线程里手动执行 `prepare_graph_run()` → 逐块 `graph.graph.stream()` → 每块用 `_detect_completed_stages()` 更新 `ProgressTracker` → `finalize_graph_run()`。
4. 页面通过轮询 `ProgressTracker` 显示 12 个阶段的进度、token 统计和已完成报告。
5. 支持暂停、恢复、停止，以及按 `incomplete_tasks.json` 断点续跑。

### 1.7 报告保存格式

- 路径：`{results_dir}/{ticker}/TradingAgentsStrategy_logs/full_states_log_{trade_date}.json`，默认 `results_dir` 是 `~/.tradingagents/logs`。
- 内容：7 份分析师报告、缺失数据任务、多空辩论全文、研究经理结论、交易员计划、风控辩论全文、最终决策。全部是 Markdown 文本。
- 同一 ticker 同一日期再跑会**覆盖**。
- 另有 `web/pdf_export.py` 的 `generate_pdf()` / `generate_markdown()` 可从 `final_state` 导出 PDF 和 Markdown。

---

## 2. 可复用功能清单（不需要重写）

| 能力 | 复用方式 |
|---|---|
| 整条多智能体研究流水线 | 适配层调用 `TradingAgentsGraph.prepare_graph_run / graph.stream / finalize_graph_run` |
| 12 阶段进度追踪 | 复用 `web/progress.py` 的 `ProgressTracker` 与 `PIPELINE_STAGES` |
| 5 档评级解析 | `agents/utils/rating.py` 的 `parse_rating()`，确定性 |
| 实时报价（持仓计价） | `a_stock._tencent_quote(codes)` 批量报价；需在适配层补解析时间戳与停牌状态 |
| 代码校验 | `a_stock._normalize_ticker()`，已拒绝港股和美股 |
| 中文名解析 | `a_stock.resolve_ticker()`（当前依赖 mootdx，见第 4 节问题 1） |
| 行业分类 | 东财 F10 `RPT_F10_BASIC_ORGINFO` 的 EM2016 行业，经 `a_stock._em_get` 节流（第 4 步实测后从百度申万改为东财，见 `family_app/market/industry.py`） |
| 缺失数据告警 | `final_state["missing_data_tasks"]`，可直接在报告页展示 |
| 未来函数防护 | `a_stock._is_historical()` / `_snapshot_notice()`，按北京日期判断 |
| 报告导出 | `web/pdf_export.py` 的 `generate_pdf()` / `generate_markdown()` |
| 多 LLM provider | `llm_clients/`，config 一个键切换 |
| 东财限流 | `a_stock._em_get()`，模块级串行节流 |

---

## 3. 需要新增的功能

| 模块 | 新增内容 | 是否碰原代码 |
|---|---|---|
| B 账户 | 用户表、Argon2 密码哈希、登录 / 退出、管理员建号、会话内身份 | 否 |
| 数据库 | SQLite + SQLAlchemy 2.x 仓储层，所有查询强制带 `user_id` | 否 |
| C 持仓 | 持仓 CRUD、报价服务（带时间戳、过期判定、停牌识别）、Decimal 精确计算 | 否 |
| D 风险 | 单股集中度、行业集中度、浮亏、三种压力情景、可配置阈值、中文解释 | 否 |
| A 研究适配 | 封装 graph 调用、每用户独立结果目录和记忆日志、全局单任务锁、报告入库、问题追问 | 否 |
| E 页面 | `st.navigation` 多页面：首页、股票研究、我的持仓、风险分析、历史报告、管理员 | 否 |
| 打包 | `pyproject.toml` 的 `packages.find` 加 `family_app*`；新增 `argon2-cffi` 依赖 | 小改配置 |

---

## 4. 审查中发现的问题

### 问题 1：中文名解析依赖通达信（实测失败）
`resolve_ticker()` 只靠 mootdx 全市场表。通达信不可达时，输入「贵州茅台」直接报错。
已实测腾讯 smartbox 接口可作为备用。修复已做成独立任务卡片。

### 问题 2：网页端会把猜错的股票名写回原始报告（实测复现）
链路：mootdx 不可达 → `web/stock_display.resolve_stock_name()` 返回 None →
`_extract_stock_name_from_text()` 从模型正文里猜名字 → 猜成「短期动量转弱」→
`web/runner.py` 落盘前调用 `normalize_report_state_mentions()`，把每处 `600519` 改写。
结果是磁盘上的原始报告被污染，模型的原话已经无法还原。

**对家庭版的影响**：适配层不调用 `normalize_report_state_mentions()`，原样保存模型输出；
公司名称用腾讯报价这种确定性来源单独存一列。原项目 web 的修复见同一张任务卡片。

### 问题 3：提示词要求报告只用代码指代股票
`build_instrument_context()` 要求「在每份报告里都使用这个 ticker」，所以正文几乎不出现公司名。
家庭版在报告头部用确定性来源显示「代码 + 名称 + 行情时间」，不改提示词。

### 问题 4：原版网页的默认分析日期用本机日期
`web/components/sidebar.py` 的 `date.today()` 在海外是本地日期。北京已经是第二天时，
当天的分析会被判成复盘历史。家庭版改用 `a_stock._market_today()`（北京日期）。

### 问题 5：大量状态写在全局路径，不分用户

| 文件 | 谁写 | 多用户风险 |
|---|---|---|
| `~/.tradingagents/logs/{ticker}/...json` | `_log_state` | 同股同日互相覆盖，历史列表全员可见 |
| `~/.tradingagents/memory/trading_memory.md` | 记忆日志 | A 的过往决策会注入 B 的分析 |
| `~/.tradingagents/cache/checkpoints/{ticker}.db` | 断点 | 同股同日两人续跑会串 |
| `~/.tradingagents/incomplete_tasks.json` | web | 全员共享 |
| `~/.tradingagents/missing_data_tasks.json` | 数据层 | 全员共享 |
| `~/.tradingagents/llm_config.json` | web 侧栏 | 全员共享 |

`results_dir`、`memory_log_path`、`data_cache_dir` 都能通过 config 按次传入，所以适配层可以
不改原代码就做到每用户隔离。后三项是硬编码路径，只影响补数与续跑，家庭版不使用这些功能即可规避。

### 问题 6：数据层配置是进程级全局变量
`dataflows/config.py` 的 `set_config()` 修改模块级 `_config`。同一进程里并发跑两个研究，
后启动的会覆盖前一个的数据层配置。家庭版用**全局单任务锁**：同一时间只跑一个研究，其余排队。
这同时避免东财限流被打爆、也控制 LLM 费用。

### 问题 7：部分数据在海外网络缺失
通达信不可用，东财资金流偶发断连。部署到中国大陆云服务器后预计改善，需在 Phase 5 部署前复测。

---

## 5. 关键架构决策

### 决策 1：新代码放在独立包 `family_app/`，独立入口与端口
- **为什么**：原项目 `web/` 是单页应用，状态全在 `session_state`，改造成多用户等于重写。独立包可以随时同步上游更新。
- **复用**：只通过公开函数调用 `tradingagents.*`，并复用 `web/progress.py`。
- **更简单的替代**：在 `web/app.py` 里加登录。改动会散落到原文件，后续合并上游冲突多，不推荐。
- **升级影响**：上游改 `TradingAgentsGraph` 接口时，只需改一个适配文件。
- **运行影响**：`streamlit run family_app/ui/app.py --server.port 8502`，与原版 8501 并存。

### 决策 2：密码哈希用 Argon2id（`argon2-cffi`）
- **为什么**：OWASP 首选算法，库自带随机盐、参数编码与「需要重新哈希」检测，不容易用错。
- **更简单的替代**：标准库 `hashlib.scrypt`，零依赖、也安全，但盐和参数要自己管理。
- **影响**：新增一个依赖，有 Windows 预编译包。加之前按 CLAUDE.md 要求跑 `uv lock --dry-run`。

### 决策 3：SQLite + SQLAlchemy 2.x
- **为什么**：SQLAlchemy 已在环境里（传递依赖），换 PostgreSQL 只改连接串。仓储层每个查询函数签名都必须带 `user_id`，从结构上防止越权。
- **更简单的替代**：标准库 `sqlite3` 手写 SQL。更轻，但迁移 PostgreSQL 时要改 SQL 方言。
- **影响**：数据库文件放 `family_data/`（gitignore），路径可用环境变量 `FAMILY_DATA_DIR` 覆盖。会把 SQLAlchemy 写进显式依赖。

### 决策 4：金额计算用 `Decimal`，纯函数，不碰 LLM
- 持仓成本、市值、盈亏、收益率、权重、集中度、压力情景都写成无副作用的纯函数，输入是数据类，输出是数据类。
- 每个函数配 pytest，用手算样例校验。显示时统一保留两位小数，比例保留两位百分比。

### 决策 5：行情显示「来源 + 时间 + 状态」三件套
- 报价来自腾讯，解析字段 30 的北京时间戳。
- 状态分三档：交易时段内且时间戳在几分钟内为「实时」；非交易时段为「最近收盘价」；取不到时用新浪日 K 最后一根并标「非实时，截至 X 日」。
- 停牌或价格为 0 时明确标出，不参与「实时」显示。
- 节假日日历第一版不内置，界面显示原始时间戳，由用户判断。

### 决策 6：「想研究的问题」用研究后追问实现
- 原流水线没有「用户问题」输入，改提示词会碰核心代码。
- 做法：研究完成后，把用户问题 + 已保存的报告交给模型回答，并要求只基于报告内容、不足处明确说明。
- 也可以在没有新研究的情况下，对历史报告追问。

### 决策 7：Streamlit 登录状态放 `session_state`
- 刷新页面需要重新登录。第一版可接受，部署阶段再加签名 cookie。
- Streamlit 自带的 `st.login` 只支持 OIDC 第三方登录，不适合家庭内部账号。

---

## 6. 建议的 MVP 目录结构

```
TradingAgents-astock-main/
├── tradingagents/ cli/ web/          # 原项目，不动
├── family_app/
│   ├── __init__.py
│   ├── settings.py                    # 数据目录、阈值默认值、环境变量
│   ├── database/
│   │   ├── models.py                  # User / Holding / Watchlist / Report / RiskSettings
│   │   ├── session.py                 # engine 与会话工厂
│   │   └── repositories.py            # 所有查询强制带 user_id
│   ├── auth/
│   │   ├── passwords.py               # Argon2 哈希与校验
│   │   └── service.py                 # 登录、建号、改密、权限检查
│   ├── market/
│   │   └── quotes.py                  # 腾讯报价适配：时间戳、停牌、过期判定、名称、行业
│   ├── portfolio/
│   │   └── calculations.py            # 纯函数：市值、成本、盈亏、权重
│   ├── risk/
│   │   ├── rules.py                   # 集中度、浮亏、阈值判定
│   │   ├── scenarios.py               # 压力情景
│   │   └── explain.py                 # 中文解释（模板为主，LLM 可选）
│   ├── research/
│   │   ├── adapter.py                 # 调用 TradingAgentsGraph，每用户隔离，全局单任务锁
│   │   └── followup.py                # 基于报告的追问
│   └── ui/
│       ├── app.py                     # 入口：登录、st.navigation
│       └── pages/                     # 首页 / 研究 / 持仓 / 风险 / 历史 / 管理
├── tests/family_app/                   # 新测试，全部 mock，不耗 LLM 额度
├── family_data/                        # SQLite 与每用户结果，gitignore
└── docs/family_app/                    # 本文档与后续设计说明
```

---

## 7. 开发任务清单

| 顺序 | 模块 | 内容 | 验收 |
|---|---|---|---|
| 1 | 基础 | `family_app` 骨架、settings、gitignore、依赖 | 全量旧测试仍通过 |
| 2 | 数据库 | 模型、会话、仓储层 | 隔离测试：A 查不到 B |
| 3 | 账户 | Argon2、登录、管理员建号 CLI | 密码不落明文；错误密码拒绝 |
| 4 | 行情 | 报价适配、时间戳、停牌、过期 | mock 测试 + 一次真实报价 |
| 5 | 持仓 | 计算纯函数 + CRUD | 手算样例全部一致 |
| 6 | 风险 | 规则、情景、阈值、解释 | 边界值测试 |
| 7 | 研究 | 适配层、单任务锁、入库、追问 | mock graph 集成测试 + 一次真实研究 |
| 8 | 页面 | 六个中文页面 | 两个账户实际登录走通 |
| 9 | 历史 | 列表、查看、导出 PDF | 只能看到自己的 |
| 10 | 验收 | README、已知限制 | Phase 5 清单逐条勾选 |

---

## 8. 许可证

- 原项目 Apache-2.0，`LICENSE` 与 `NOTICE` 必须保留。
- 家庭版对原文件的修改需标明；新增文件可在 `NOTICE` 追加一段「Family A-Share Copilot modifications」。
- 原项目「仅供学习研究」的免责声明，在家庭版每个研究页面和报告头部保留。
