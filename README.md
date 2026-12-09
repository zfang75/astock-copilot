<h1 align="center">多空研究台</h1>

<p align="center">
  <b>A 股多智能体投研与组合风险工作台</b><br>
  Bull-Bear Research Desk · a multi-agent LLM research workbench for China A-shares
</p>

<p align="center">
  <img alt="License" src="https://img.shields.io/badge/License-Apache_2.0-blue"/>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white"/>
  <img alt="LangGraph" src="https://img.shields.io/badge/Agents-LangGraph-1C3C3C"/>
  <img alt="Streamlit" src="https://img.shields.io/badge/UI-Streamlit-FF4B4B?logo=streamlit&logoColor=white"/>
  <img alt="Tests" src="https://img.shields.io/badge/tests-1295%2F1303_passed-yellowgreen"/>
  <img alt="Deploy" src="https://img.shields.io/badge/deploy-Docker_%2B_Caddy-2496ED?logo=docker&logoColor=white"/>
</p>

<p align="center">
  <a href="#-项目亮点">项目亮点</a> ·
  <a href="#-功能">功能</a> ·
  <a href="#-架构">架构</a> ·
  <a href="#-设计取舍">设计取舍</a> ·
  <a href="#-快速开始">快速开始</a> ·
  <a href="#-文档">文档</a>
</p>

**输入一只 A 股，7 位 AI 分析师分头研究，多空双方辩论、三方风控之后给出评级和研究报告。同时自动统计这些评级过去到底准不准。**

在这个核心能力之外，多空研究台还提供持仓与组合风险、规则选股、投资大师原则对照和个股图表，组成一个完整的多用户 Web 平台。它已经通过 HTTPS 部署在香港云服务器上，供小范围受邀用户使用。

> ⚠️ **定位**：这是给有经验的个人投资者用的**研究工具**，采用邀请制，账户只能由管理员开通。
> 它不下单、不连接券商、不构成投资建议。AI 给出的评级是未经充分验证的模型意见。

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

## ✨ 项目亮点

- **多智能体投研**：基于 LangGraph 的研究流程：7 位分析师（技术、情绪资金、新闻、基本面、政策、游资、解禁）→ 多空辩论 → 三方风控 → 5 档评级。研究分简单和深度两种模式，可以附带问题，也可以追问。
- **诚实统计 AI 准确率**：每份报告都会在 5 / 20 / 60 个交易日后由后台自动结算，统计方向正确率、相对沪深 300 的超额收益，以及评级是否单调。样本不足时页面会明确提示。
- **数字由程序算，模型只解读**：盈亏、风险集中度、压力情景、财务条目和准确率都由纯函数计算，测试里的预期值是手算后写成字面量的。模型只负责解释算好的数字，减少幻觉。
- **生产级多用户平台**：用户隔离做在仓储层，密码用 Argon2id，登录有限流，令牌只存 SHA-256，会花钱的调用先过每日配额。部署用 Docker Compose + Caddy，自动管理 HTTPS 证书。
- **工程质量**：平台代码约 1 万行，全部测试离线运行、不消耗模型额度（全仓 1303 项测试）。页面用 Streamlit `AppTest` 驱动，安全审查有书面记录。

## 🧩 我在上游基础上做了什么

本项目 fork 自 [TradingAgents](https://github.com/TauricResearch/TradingAgents) 的 A 股特化版 [TradingAgents-Astock](https://github.com/simonlin1212/TradingAgents-astock)。

| | 上游提供 | 本项目新增 / 改动 |
|---|---|---|
| 研究引擎 | 多智能体框架、A 股数据层（`tradingagents/`） | 只通过公开接口调用；修复了数据层的若干问题（记录在 `CHANGELOG.md`） |
| 产品形态 | 命令行 + 单用户 Web 界面 | **完整的多用户平台 `family_app/`**：账户、配额、研究队列、持仓风险、选股、大师视角、个股看板、准确率 |
| 准确率 | 下次研究同一只股票时才结算上一条，多数报告永远不会被统计 | 改为后台按日线自动结算，用前复权价计算收益 |
| 部署 | — | Docker Compose + Caddy（HTTPS）、数据库备份、证书到期检查 |

`family_app/` 这个目录名沿用自早期的家庭版，不影响使用。

## 📋 功能

| 模块 | 说明 | 调用模型 |
|---|---|:---:|
| **股票研究** | 输入代码或中文名，分析师分头研究，多空辩论、三方风控后给出 5 档评级与报告，可附问题、可追问。简单模式 4 位分析师约 5 分钟，深度模式 7 位约 10 分钟 | ✅ |
| **AI 准确率** | 每份报告的评级在 5 / 20 / 60 个交易日后的实际表现：方向正确率、相对沪深 300 的超额、按评级是否单调。样本不足 20 条时明说不可靠 | — |
| **投资大师视角** | 按巴菲特、段永平、芒格公开阐述的原则逐条对照，共 18 条：8 条由程序按近 5 年年报计算，10 条由模型对照材料判断，资料不足的标「信息不足」 | ✅ |
| **今日关注** | 每人设定偏好（稳健 / 平衡 / 进取、行业、排除项），每天收盘后从市值前 1500 的股票中按规则筛出研究候选，附数据理由 | — |
| **选股器** | 8 个因子的上下限与权重、行业筛选，按排名百分位打分。策略按人保存，结果可导出 CSV | — |
| **个股看板** | 前复权 K 线与均线、成交量、近 5 年财务趋势、PE / PB 历史分位、同行业对比 | — |
| **持仓与风险** | 持仓成本、市值、浮动盈亏；单股 / 行业集中度、浮亏提醒、三类压力情景，阈值每人可调。AI 解读只解释程序算好的数字 | 解读时 ✅ |
| **账户** | 管理员开通账户、重置密码、停用账户；30 天保持登录；每人每天有模型调用配额 | — |

## 🏗 架构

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

**技术栈**：Python 3.12 · LangGraph / LangChain · Streamlit · Altair · SQLite + SQLAlchemy · Argon2id · Docker Compose · Caddy · pytest

平台只通过公开接口（`prepare_graph_run` / `graph.stream` / `finalize_graph_run`）调用上游引擎，因此升级上游时改动面很小。

## ⚖️ 设计取舍

<details open>
<summary><b>数字由程序算，模型只解读</b></summary>

持仓盈亏、风险集中度、压力情景、大师视角里的财务条目、准确率统计都是纯函数，测试里的预期值是手算后写成字面量的。模型拿到的是算好的数字，提示词明确要求它不得自行计算。
</details>

<details open>
<summary><b>数据宁缺勿错</b></summary>

- 每个价格都带来源、行情时间和状态（实时 / 收盘价 / 可能已过期 / 疑似停牌）；取不到就显示「暂无」，不当成 0。
- 复盘历史日期时，数据层按分析日截断，防止未来数据混入。
- 主要数据源都有备用：K 线新浪 → 腾讯，资金流东财 → 新浪，股东数据通达信 → 东财。
- 统计收益一律用前复权价，避免分红送转把收益算错。
</details>

<details open>
<summary><b>把模型输出当作不可信输入</b></summary>

- 大师视角只接受既定条目和四个状态词。出现买卖指令、目标价，或以「我认为」口吻冒充大师本人的句子，整句隐藏。
- 所有模型文字转义后再显示，Markdown 图片会被移除，防止外部文本诱导模型输出带数据的图片链接。
</details>

<details open>
<summary><b>诚实地统计准确率</b></summary>

口径复用上游 `tradingagents.performance`：方向正确率只统计有方向的评级，用超额收益判定对错，样本少于 20 条时页面明确提示。

上线头几天的 19 份研究（5 日持有期）里，14 条有方向的判断中 11 条正确。但这 19 份里有 13 份是「偏谨慎」，只有 1 份「偏积极」，模型明显偏空。样本还远不够下结论，而暴露这类偏差正是这个页面的用途。
</details>

<details open>
<summary><b>多用户安全</b></summary>

- 用户隔离做在仓储层，越权访问和数据不存在返回同一个错误。
- 密码用 Argon2id 哈希；登录失败计数原子更新，并按来源限流。
- 保持登录的令牌只存 SHA-256，且只能由服务端写进 HttpOnly Cookie。
- 会花钱的操作先过每日配额；页面出错不暴露堆栈。

审查记录见 [`docs/family_app/SECURITY_REVIEW.md`](docs/family_app/SECURITY_REVIEW.md)。
</details>

<details open>
<summary><b>图表配色经过校验</b></summary>

红绿色弱的人几乎无法区分红涨绿跌，所以 K 线阳线空心、阴线实心，涨跌数字同时带箭头和正负号，均线也避开与红绿冲突的颜色。
</details>

## 🚀 快速开始

需要 Python 3.10+（开发与测试用 3.12）和 [uv](https://docs.astral.sh/uv/)。

```bash
git clone https://github.com/zfang75/astock-copilot.git
cd astock-copilot
uv venv --python 3.12 .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
uv pip install -e .
```

复制模板并填入模型的 API Key（`.env` 已被 `.gitignore` 排除，不会提交）：

```bash
cp .env.example .env
```

创建第一个管理员。管理员只能在命令行创建，网页上没有初始化入口：

```bash
python -m family_app.auth.cli init-admin
```

启动服务，然后在浏览器打开 `http://localhost:8502`：

```bash
python -m family_app
```

配置项、计算口径、数据来源和已知限制见 [使用与运维手册](docs/USER_GUIDE.md)。

## 🌐 部署

生产环境使用 Docker Compose：应用容器只绑定 `127.0.0.1`，对外只经过 Caddy。Caddy 自动申请和续期 Let's Encrypt 证书，支持域名和 IP 两种入口。数据库备份和证书到期检查都有命令行工具。完整步骤见 [`docs/family_app/DEPLOY.md`](docs/family_app/DEPLOY.md)。

## 🧪 测试

```bash
python -m pytest tests/
```

用最新依赖新装后（2026-12-09 实测）结果为 **1295 passed / 8 failed / 14 skipped**，跳过的是未安装可选依赖的测试。8 项失败都来自依赖的新版本，不涉及平台代码：7 项是 `tests/test_llm_timeout.py` 里伪造 HTTP 错误的写法不兼容 openai 3.66；1 项是 `tests/test_output_token_limit.py`，langchain-anthropic 1.9 对带日期的 Claude 模型 ID 默认输出上限变为 4096。平台测试在 `tests/family_app/`，全部离线运行、不消耗模型额度。

## 📁 项目结构

```
family_app/          平台代码（本项目新增）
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

## 📚 文档

| 文档 | 内容 |
|---|---|
| [使用与运维手册](docs/USER_GUIDE.md) | 安装、配置项、计算口径、数据来源、安全与隐私、已知限制 |
| [部署](docs/family_app/DEPLOY.md) | 模型配置、服务器准备、HTTPS、备份恢复、更新 |
| [安全审查](docs/family_app/SECURITY_REVIEW.md) | 威胁模型与逐项审查 |
| [界面设计](docs/family_app/UI_DESIGN.md) | 图表形式与配色校验结果 |
| [模型实测](docs/family_app/MODEL_TEST.md) | 各模型的耗时、费用与准确性检查 |
| [变更记录](CHANGELOG.md) | 版本与本地改动 |
| [上游说明](docs/upstream/README.md) | TradingAgents-Astock 原始文档：引擎、数据源、CLI |

## 🗺 路线图

- [x] 多用户账户、持仓与组合风险、多智能体研究与追问
- [x] HTTPS 部署、保持登录、每日配额、数据库备份
- [x] 今日关注、投资大师视角
- [x] 专业版：AI 准确率、个股看板、自定义选股器
- [ ] 选股策略回测
- [ ] 交易流水、已实现盈亏与手续费，对比沪深 300 的组合表现
- [ ] 价格 / 公告 / 风险阈值提醒
- [ ] 研究任务进程隔离，支持并发
- [ ] 换用 PostgreSQL 与任务队列，支持更多用户

## 📜 合规说明

本项目是研究工具，代码以 Apache 2.0 开源，**不提供证券投资咨询服务**。在中国内地向公众提供证券投资咨询（包括荐股、评级）需要证监会颁发的业务资格，对公众提供生成式 AI 服务还需要完成相应备案。因此平台采用邀请制，不开放公开注册，也不收费。如果要面向公众运营，请先咨询专业律师。

## 🙏 致谢与许可证

- [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents)：多智能体交易研究框架（[论文](https://arxiv.org/abs/2412.20138)）
- [simonlin1212/TradingAgents-astock](https://github.com/simonlin1212/TradingAgents-astock)：A 股特化版本，本项目的直接基础

本项目以 [Apache License 2.0](LICENSE) 发布。上游的版权声明与改动说明见 [`NOTICE`](NOTICE) 和 [`CHANGES_FROM_UPSTREAM.md`](CHANGES_FROM_UPSTREAM.md)。
