<h1 align="center">多空研究台</h1>

<p align="center">
  <b>让 7 位 AI 分析师替你研究一只 A 股，再告诉你它们过去到底准不准。</b>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white"/>
  <img alt="LangGraph" src="https://img.shields.io/badge/Agents-LangGraph-1C3C3C"/>
  <img alt="Streamlit" src="https://img.shields.io/badge/UI-Streamlit-FF4B4B?logo=streamlit&logoColor=white"/>
  <img alt="Deploy" src="https://img.shields.io/badge/deploy-Docker_%2B_Caddy-2496ED?logo=docker&logoColor=white"/>
  <img alt="License" src="https://img.shields.io/badge/License-Apache_2.0-blue"/>
</p>

<table>
  <tr>
    <td width="50%"><img src="docs/images/home.jpg" alt="首页"/><br><sub>首页：持仓总览、风险提醒、今日关注</sub></td>
    <td width="50%"><img src="docs/images/stock-kline.jpg" alt="个股看板"/><br><sub>个股看板：前复权 K 线与均线</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/stock-valuation.jpg" alt="估值分位"/><br><sub>估值：PE / PB 近 5 年历史分位</sub></td>
    <td width="50%"><img src="docs/images/screener.jpg" alt="选股器"/><br><sub>选股器：自设因子与权重</sub></td>
  </tr>
</table>

<sub>截图均为演示账户的演示数据。</sub>

## 这是什么

多空研究台是一个**邀请制的多用户 A 股投研平台**，已通过 HTTPS 部署在香港云服务器上，供小范围用户使用。

1. **研究**：输入股票代码或中文名，7 位分析师分别从技术面、资金情绪、新闻、基本面、政策、游资、解禁七个角度研究，经过多空辩论、三方风控，最后给出 5 档评级和研究报告。
2. **验证**：每份报告的评级会在 5 / 20 / 60 个交易日后由后台自动结算，统计方向正确率和相对沪深 300 的超额收益。
3. **管理**：持仓与组合风险、规则选股、投资大师原则对照、个股图表，各页面都按用户隔离。

> 本项目是研究工具，不下单、不连接券商、不构成投资建议。

## 技术亮点

- **多智能体编排**：基于 LangGraph，按「分析师分头研究 → 多空辩论 → 风控 → 评级」组织流程。研究分简单（4 位分析师，约 5 分钟）和深度（7 位，约 10 分钟）两种模式，支持追问。
- **数字由程序算，模型只解读**：盈亏、集中度、压力情景、财务指标、准确率全部由纯函数计算，测试预期值是手算的字面量。模型只负责解释，从根上减少幻觉。
- **诚实的准确率统计**：上游只在下次研究同一只股票时才结算上一条，多数报告永远不会被统计。本项目改为后台按日线自动结算，用前复权价计算收益，样本不足时明确提示。
- **数据宁缺勿错**：每个价格都标注来源、时间和状态，取不到就显示「暂无」。复盘历史时按分析日截断数据，防止未来数据混入。主要数据源都有备用源。
- **把模型输出当不可信输入**：只接受预设格式，过滤买卖指令和目标价；所有文字转义后显示，并移除 Markdown 图片，防止数据外泄。
- **多用户安全**：仓储层强制按 `user_id` 隔离；密码用 Argon2id；登录限流；令牌只存哈希；每人每天有模型调用配额。见[安全审查](docs/family_app/SECURITY_REVIEW.md)。

## 架构

```mermaid
flowchart LR
    U[浏览器] -->|HTTPS| C[Caddy]
    C --> A["Streamlit 平台<br/>family_app/"]
    A --> DB[(SQLite)]
    A -->|研究队列| E["多智能体引擎<br/>tradingagents/"]
    E --> L[LLM<br/>DeepSeek / 通义千问 / OpenAI 等]
    E --> D[A 股数据<br/>通达信 · 东财 · 新浪 · 腾讯等]
    A -->|规则计算| D
```

**技术栈**：Python · LangGraph / LangChain · Streamlit · Altair · SQLite + SQLAlchemy · Argon2id · Docker Compose · Caddy · pytest

## 我做了什么

本项目 fork 自 [TradingAgents-Astock](https://github.com/simonlin1212/TradingAgents-astock)（源自 [TradingAgents](https://github.com/TauricResearch/TradingAgents)）。上游提供多智能体引擎和 A 股数据层（`tradingagents/`）。在此基础上，我做了这些：

- 开发了完整的多用户 Web 平台 `family_app/`（约 1 万行），包括账户、配额、研究队列、持仓风险、选股器、今日关注、大师视角、个股看板、准确率页。
- 重做了准确率结算机制，并修复了数据层的若干问题。
- 完成生产部署：Docker Compose + Caddy 自动 HTTPS，以及数据库备份和证书检查工具。
- 编写了平台测试 `tests/family_app/`：全部离线运行、不消耗模型额度。

## 快速开始

```bash
git clone https://github.com/zfang75/astock-copilot.git && cd astock-copilot
uv venv --python 3.12 .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
uv pip install -e .
cp .env.example .env                                       # 填入模型 API Key
python -m family_app.auth.cli init-admin                   # 创建管理员
python -m family_app                                       # 打开 http://localhost:8502
```

- 部署：[`docs/family_app/DEPLOY.md`](docs/family_app/DEPLOY.md)
- 配置项与计算口径：[使用手册](docs/USER_GUIDE.md)

## 测试

```bash
python -m pytest tests/
```

全仓共 1303 项测试。用最新依赖新装后（2026-12-09 实测）结果为 1295 passed / 8 failed / 14 skipped。失败的 8 项都来自 openai 3.66 和 langchain-anthropic 1.9 的接口变化，平台测试全部通过。

## 文档

[使用手册](docs/USER_GUIDE.md) · [部署](docs/family_app/DEPLOY.md) · [安全审查](docs/family_app/SECURITY_REVIEW.md) · [界面设计](docs/family_app/UI_DESIGN.md) · [模型实测](docs/family_app/MODEL_TEST.md) · [变更记录](CHANGELOG.md) · [上游说明](docs/upstream/README.md)

## 路线图

- [ ] 选股策略回测
- [ ] 交易流水与已实现盈亏，对比沪深 300
- [ ] 价格 / 公告 / 风险阈值提醒
- [ ] 研究任务并发，迁移 PostgreSQL

## 合规与许可

在中国内地向公众提供证券投资咨询需要证监会业务资格，因此平台采用邀请制，不公开注册、不收费。

代码以 [Apache 2.0](LICENSE) 开源。上游版权与改动说明见 [`NOTICE`](NOTICE) 和 [`CHANGES_FROM_UPSTREAM.md`](CHANGES_FROM_UPSTREAM.md)。感谢 [TauricResearch/TradingAgents](https://github.com/TauricResearch/TradingAgents)（[论文](https://arxiv.org/abs/2412.20138)）与 [simonlin1212/TradingAgents-astock](https://github.com/simonlin1212/TradingAgents-astock)。
