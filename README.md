<h1 align="center">多空研究台</h1>

<p align="center">
  <b>A 股多智能体投研与组合风险工作台</b><br>
  Bull-Bear Research Desk · an invite-only A-share research workbench built on multi-agent LLM debate
</p>

<p align="center">
  <img alt="License" src="https://img.shields.io/badge/License-Apache_2.0-blue"/>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white"/>
  <img alt="Streamlit" src="https://img.shields.io/badge/UI-Streamlit-FF4B4B?logo=streamlit&logoColor=white"/>
  <img alt="Tests" src="https://img.shields.io/badge/tests-1303_passed-2ea44f"/>
  <img alt="Deploy" src="https://img.shields.io/badge/deploy-Docker_%2B_Caddy-2496ED?logo=docker&logoColor=white"/>
</p>

> **定位**：给有经验的个人投资者用的**研究工具**，邀请制，账户只能由管理员开通。
> 不下单、不连接券商、不构成投资建议；AI 给出的评级是未经充分验证的模型意见。

多空研究台在开源多智能体框架 [TradingAgents](https://github.com/TauricResearch/TradingAgents) 及其 A 股特化版
[TradingAgents-Astock](https://github.com/simonlin1212/TradingAgents-astock) 之上，做了一个完整的多用户 Web 平台：
7 位 AI 分析师写研究报告、多空双方辩论后给出评级；同时提供持仓与组合风险、规则选股、投资原则对照、
个股图表，以及一个**如实统计 AI 准不准**的准确率页面。目前部署在一台香港云服务器上，供小范围受邀用户使用。

<table>
  <tr>
    <td width="50%"><img src="docs/images/home.jpg" alt="首页：持仓总览与今日关注"/><br><sub>首页：持仓总览、风险提醒、今日关注</sub></td>
    <td width="50%"><img src="docs/images/stock-kline.jpg" alt="个股看板：K 线与成交量"/><br><sub>个股看板：前复权 K 线、MA20 / MA60、成交量</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/stock-valuation.jpg" alt="估值历史与分位"/><br><sub>估值：PE / PB 近 5 年走势与 30 / 50 / 70% 分位</sub></td>
    <td width="50%"><img src="docs/images/screener.jpg" alt="自定义选股器"/><br><sub>选股器：自设条件与因子权重，导出 CSV</sub></td>
  </tr>
</table>

<sub>截图均为本地演示账户的演示数据。</sub>

---

## 功能

| 模块 | 说明 | 调用模型 |
|---|---|:---:|
| **股票研究** | 输入代码或中文名，7 位分析师（技术、情绪资金、新闻、基本面、政策、游资、解禁）分头研究，多空辩论、三方风控后给出 5 档评级与报告；可附问题、可追问。简单模式 4 位分析师约 5 分钟，深度模式 7 位约 10 分钟 | ✅ |
| **AI 准确率** | 每份报告的评级在 5 / 20 / 60 个交易日后的实际表现：方向正确率、相对沪深 300 的超额、按评级是否单调；样本不足 20 条时明说不可靠 | — |
| **投资大师视角** | 按巴菲特、段永平、芒格公开阐述的原则逐条对照（18 条）：8 条由程序按近 5 年年报计算，10 条由模型对照材料判断，资料不足标「信息不足」 | ✅ |
| **今日关注** | 每人设偏好（稳健 / 平衡 / 进取、行业、排除项），每天收盘后从市值前 1500 中按规则筛出研究候选，附数据理由 | — |
| **选股器** | 8 个因子的上下限与权重、行业筛选，排名百分位打分；策略按人保存，结果导出 CSV | — |
| **个股看板** | 前复权 K 线与均线、成交量、近 5 年财务趋势、PE / PB 历史分位、同行业对比 | — |
| **持仓与风险** | 持仓成本、市值、浮动盈亏；单股 / 行业集中度、浮亏提醒、三类压力情景，阈值每人可调；AI 解读只解释程序算好的数字 | 解读时 ✅ |
| **账户** | 管理员开通账户、重置密码、停用；30 天保持登录；每人每天的模型调用配额 | — |

## 架构

```mermaid
flowchart LR
    U[浏览器] -->|HTTPS| C[Caddy<br/>Let's Encrypt]
    C --> A["Streamlit 应用 · family_app/<br/>页面 · 账户 · 配额 · 后台任务"]
    A --> DB[(SQLite<br/>按 user_id 隔离)]
    A -->|研究队列，单 worker| E["多智能体引擎 · tradingagents/<br/>7 分析师 → 多空辩论 → 风控 → 评级"]
    E --> L[LLM<br/>DeepSeek / 通义千问 / OpenAI 等]
    E --> D["A 股数据层<br/>通达信 · 东方财富 · 新浪 · 腾讯 · 同花顺 · 财联社"]
    A -->|规则计算，不调模型| D
```

- `tradingagents/`：上游的多智能体引擎与 A 股数据层。平台只通过公开接口调用它（`prepare_graph_run` / `graph.stream` / `finalize_graph_run`），对数据层做过少量修复，均记录在 `CHANGELOG.md`。
- `family_app/`：本项目的平台代码（目录名沿用早期的家庭版，不影响使用）。

## 设计上的几个取舍

**数字由程序算，模型只解读。** 持仓盈亏、风险集中度、压力情景、大师视角里的财务条目、准确率统计都是纯函数，测试里的预期值是手算后写成字面量的。模型拿到的是算好的数字，提示词明确要求不得自行计算。

**数据宁缺勿错。** 每个价格都带来源、行情时间和状态（实时 / 收盘价 / 可能已过期 / 疑似停牌）；取不到就显示「暂无」，不当成 0。复盘历史日期时数据层按分析日截断，防止未来数据混入。主要数据源都有备用：K 线新浪 → 腾讯，资金流东财 → 新浪，股东数据通达信 → 东财；统计收益一律用前复权价，避免分红送转把收益算错。

**模型输出当不可信输入。** 大师视角只接受既定条目和四个状态词，含买卖指令、目标价、「我认为」式冒充本人的句子整句隐藏；所有模型文字转义后显示，Markdown 图片被移除（防止外部文本诱导模型输出带数据的图片链接）。

**诚实地统计准确率。** 准确率复用上游 `tradingagents.performance` 的口径：方向正确率只看有方向的评级、用超额收益判定，样本少于 20 条时页面明确提示。上游只在下次研究同一只股票时才结算上一条，多数报告永远不会被统计，这里改为后台按日线自动结算。上线头几天的 19 份研究（5 日持有期）中，14 条有方向的判断 11 条正确；但 19 份里 13 份是「偏谨慎」、只有 1 份「偏积极」，模型明显偏空——样本还远不够下结论，而这类偏差正是这个页面要暴露的。

**多用户安全。** 用户隔离做在仓储层（越权与不存在返回同一个错误）；密码 Argon2id，登录失败计数原子更新、按来源限流；保持登录的令牌只存 SHA-256、只能由服务端写进 HttpOnly Cookie；会花钱的操作先过每日配额；页面出错不暴露堆栈。审查记录见 [`docs/family_app/SECURITY_REVIEW.md`](docs/family_app/SECURITY_REVIEW.md)。

**图表配色经过校验。** 红涨绿跌对红绿色弱几乎无法区分，所以 K 线阳线空心、阴线实心，涨跌数字同时带箭头和正负号；均线避开与红绿冲突的颜色。

## 快速开始

需要 Python 3.10+（开发与测试用 3.12）和 [uv](https://docs.astral.sh/uv/)。以下命令以 Windows 为例，macOS / Linux 把 `.venv/Scripts/python.exe` 换成 `.venv/bin/python`。

```bash
uv venv --python 3.12 .venv
```

```bash
uv pip install --python .venv/Scripts/python.exe -e .
```

复制模板，填入模型的 API Key（`.env` 已被 `.gitignore` 排除，不会提交）：

```bash
cp .env.example .env
```

创建第一个管理员（只能在命令行创建，网页上没有初始化入口）：

```bash
.venv/Scripts/python.exe -m family_app.auth.cli init-admin
```

启动，浏览器打开 `http://localhost:8502`：

```bash
.venv/Scripts/python.exe -m family_app
```

配置项、计算口径、数据来源和已知限制见 [使用与运维手册](docs/USER_GUIDE.md)。

## 部署

生产环境是 Docker Compose：应用容器只绑定 `127.0.0.1`，对外只经过 Caddy（自动申请与续期 Let's Encrypt 证书，支持域名与 IP 两个入口）。数据库备份与证书到期检查有命令行工具。完整步骤见 [`docs/family_app/DEPLOY.md`](docs/family_app/DEPLOY.md)。

## 测试

```bash
.venv/Scripts/python.exe -m pytest tests/
```

干净环境应为 **1303 passed / 14 skipped / 0 failed**（跳过的是未安装的可选依赖）。平台测试在 `tests/family_app/`，全部离线、不消耗模型额度，页面用 Streamlit `AppTest` 驱动。

## 项目结构

```
family_app/          平台代码
  auth/              账户、密码、登录防护、保持登录
  database/          数据表与仓储层（每个函数都要求 user_id）
  portfolio/ risk/   持仓估值、风险规则（纯函数）
  research/          研究队列、追问、研究模式
  picks/             今日关注（候选范围、偏好、打分）
  screener/          自定义选股器
  masters/           投资大师视角（原则清单、量化条目、模型输出校验）
  track/             AI 准确率（前复权结算、统计）
  charts/            个股图表（取数、Altair 图表）
  market/            行情、行业、交易时段
  ui/                Streamlit 页面与组件
  ops/               备份、证书检查
tradingagents/       上游多智能体引擎与 A 股数据层
cli/  web/           上游命令行与原版 Web 界面（平台复用其中的进度与统计组件）
tests/               测试（tests/family_app/ 为平台测试）
deploy/              Caddy 配置
docs/                使用手册、部署、设计与安全审查、上游原始说明
scripts/             演示账户、模型基准测试等工具脚本
```

## 文档

| 文档 | 内容 |
|---|---|
| [使用与运维手册](docs/USER_GUIDE.md) | 安装、配置项、计算口径、数据来源、安全与隐私、已知限制 |
| [部署](docs/family_app/DEPLOY.md) | 模型配置、服务器准备、HTTPS、备份恢复、更新 |
| [安全审查](docs/family_app/SECURITY_REVIEW.md) | 威胁模型与逐项审查 |
| [界面设计](docs/family_app/UI_DESIGN.md) | 图表形式与配色校验结果 |
| [模型实测](docs/family_app/MODEL_TEST.md) | 各模型的耗时、费用与准确性检查 |
| [变更记录](CHANGELOG.md) | 版本与本地改动 |
| [上游说明](docs/upstream/README.md) | TradingAgents-Astock 原始文档：引擎、数据源、CLI |

## 路线图

- [x] 多用户账户、持仓与组合风险、多智能体研究与追问
- [x] HTTPS 部署、保持登录、每日配额、数据库备份
- [x] 今日关注、投资大师视角
- [x] 专业版：AI 准确率、个股看板、自定义选股器
- [ ] 选股策略回测
- [ ] 交易流水、已实现盈亏与手续费，对比沪深 300 的组合表现
- [ ] 价格 / 公告 / 风险阈值提醒
- [ ] 研究任务进程隔离，支持并发
- [ ] 换用 PostgreSQL 与任务队列，支持更多用户

## 合规说明

本项目是研究工具，代码以 Apache 2.0 开源，**不提供证券投资咨询服务**。在中国内地向公众提供证券投资咨询（包括荐股、评级）需要证监会颁发的业务资格；对公众提供生成式 AI 服务还需要完成相应备案。因此平台采用邀请制，不开放公开注册、不收费。若要面向公众运营，请先咨询专业律师。

## 致谢与许可证

- [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents)：多智能体交易研究框架（[论文](https://arxiv.org/abs/2412.20138)）
- [simonlin1212/TradingAgents-astock](https://github.com/simonlin1212/TradingAgents-astock)：A 股特化版本，本项目的直接基础

本项目以 [Apache License 2.0](LICENSE) 发布。上游的版权声明与改动说明见 [`NOTICE`](NOTICE) 和 [`CHANGES_FROM_UPSTREAM.md`](CHANGES_FROM_UPSTREAM.md)。
