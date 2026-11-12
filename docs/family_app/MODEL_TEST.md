# 家投研 AI · 模型兼容性与实测记录

> 更新：2026-11-12。DeepSeek 与 Qwen 的**真实调用尚未执行**：`.env` 里还没有 `DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`。
> 测试脚本已就绪并验证过（`scripts/family_benchmark.py`），填好 key 后按第 4 节运行，结果填进第 5 节。

## 1. 代码层面的兼容性审查（已完成）

原项目对两家都走 OpenAI 兼容接口（`tradingagents/llm_clients/openai_client.py`）。

| 项目 | DeepSeek | Qwen（通义千问） |
|---|---|---|
| 默认接口 | `https://api.deepseek.com` | `https://dashscope.aliyuncs.com/compatible-mode/v1`（北京） |
| API Key 变量 | `DEEPSEEK_API_KEY` | `DASHSCOPE_API_KEY` |
| 专门适配 | 有：思考模式 `reasoning_content` 往返回传；推理模型去掉 `tool_choice` | 无，走通用 OpenAI 兼容路径 |
| 能力表登记（`capabilities.py`） | `deepseek-v4-flash`、`deepseek-v4-pro`、`deepseek-reasoner`、`deepseek-chat` | 未登记，用默认能力 |
| 结构化输出失败时 | 退回自由文本（不会中断研究，但多花一次调用） | 同左 |

### 审查发现的问题

1. **`deepseek-chat`、`deepseek-reasoner` 已于 2026-07-24 停用**（DeepSeek 更新日志）。原项目的 `main.py`、模型列表、
   部分文档仍在用它们。家庭版的文档与 `.env.example` 已改为 V4 系列。原项目文件未改动。
2. **DeepSeek 当前的 Flash 模型 ID `deepseek-flash`（V4.1 Flash，2026-09-10 起）不在能力表里**，会走默认能力：
   发送 `tool_choice`（V4 思考模型不接受）、不套用 V4 的 8192 输出上限。可能导致结构化输出先失败再退回自由文本、
   推理链过长。原项目的规则是「新家族实测后再登记」，所以**暂不改能力表**；在实测确认前，快速模型用
   `deepseek-v4-flash`——它已在能力表里，DeepSeek 目前把它**临时**转到 V4.1 Flash。
   实测后如果 `deepseek-flash` 与 `deepseek-v4-flash` 行为一致，再把它登记进能力表（一行配置 + 测试）。
3. **Qwen 的 API Key 按区域绑定**，非北京区域的 key 要设 `BACKEND_URL`（见 `DEPLOY.md` 第 1 节）。

## 2. 价格（2026-11-12 查询，以官方控制台为准）

**DeepSeek**（美元 / 百万 token，<https://api-docs.deepseek.com/quick_start/pricing>）。高峰：周一至周五 UTC 01:00–04:00、06:00–10:00；非高峰为高峰的一半。

| 模型 | 输入·缓存命中（非高峰 / 高峰） | 输入·未命中 | 输出 |
|---|---|---|---|
| `deepseek-flash`（`deepseek-v4-flash` 同价） | 0.003 / 0.006 | 0.15 / 0.30 | 0.60 / 1.20 |
| `deepseek-v4-pro` | 0.022 / 0.044 | 0.66 / 1.32 | 1.98 / 3.96 |

**阿里云百炼**（人民币 / 百万 token，单次输入 ≤128K 档，<https://help.aliyun.com/zh/model-studio/model-pricing>）。

| 模型 | 北京：输入 / 输出 | 新加坡（国际）：输入 / 输出 |
|---|---|---|
| `qwen-flash` | 0.15 / 1.5 | 0.367 / 2.936 |
| `qwen-plus`（非思考） | 0.8 / 2 | 2.936 / 8.807 |
| `qwen3.6-plus` | 2 / 12 | 3.7471 / 22.4826 |

## 3. 已有的对照数据（OpenAI，本机芝加哥网络）

同一流程、同一股票的历史实测，供对比：

| 日期 | 模型（快 / 深） | 股票 | 耗时 | 输入 / 输出 token | 缺失数据 |
|---|---|---|---|---|---|
| 2026-11-12 | gpt-5.4-mini / gpt-5.4 | 600519 | 423 秒 | 177,498 / 26,954 | 3 |
| 2026-11-12 | gpt-5.4-mini / gpt-5.4-mini | 600519 | 217 秒 | — | 3 |
| 2026-11-12 | gpt-5.4-mini / gpt-5.4-mini | 002371 | 376 秒 | 177,392 / 26,628 | 5 |

一次研究约 **23 次模型调用、35 次数据工具调用、18 万输入 token**。耗时差异主要来自通达信探测（见下）。

**本机网络到数据源**（`scripts/family_benchmark.py sources`，2026-11-12）：腾讯、新浪、东财行业、东财新闻、财联社、
同花顺都正常（0.6～12 秒）；**通达信 176 秒后失败**。香港服务器上要重测。

## 4. 实测方法

在容器里运行（内存数字才贴近服务器；网站容器的 2 GB 上限同样生效）：

```bash
B="docker compose -f docker-compose.family.yml run --rm -v $PWD/scripts:/scripts:ro --entrypoint python family /scripts/family_benchmark.py"

# 兼容性探测：普通对话、工具调用、结构化输出（每个模型 3 次调用，费用可忽略）
$B probe --provider deepseek --models deepseek-v4-flash,deepseek-flash,deepseek-v4-pro
$B probe --provider qwen --models qwen-flash,qwen-plus

# 600519 完整研究
$B research --provider deepseek --quick deepseek-v4-flash --deep deepseek-v4-flash --label 快速 --out /data/bench
$B research --provider deepseek --quick deepseek-v4-flash --deep deepseek-v4-pro   --label 深度 --out /data/bench
$B research --provider qwen     --quick qwen-flash        --deep qwen-plus         --label 备用 --out /data/bench
```

Windows 本机把 `$PWD/scripts` 换成 `"$(pwd -W)/scripts"`，并在命令前加 `MSYS_NO_PATHCONV=1`。

### 判读标准

| 指标 | 来源 | 合格 |
|---|---|---|
| 兼容性 | `probe`：`chat.ok`、`tool_call.ok`、`structured.ok` | 三项都 `true`；`fell_back_to_free_text` 为 `false` |
| 结构化输出 | `research`：`structured_fallbacks` | 空列表（有内容说明某节点退回了自由文本） |
| 评级 | `rating` 与 `rating_reparsed` | 两者一致，且是五档之一 |
| 准确性 | `accuracy`：PE（TTM）、总市值与腾讯行情对照（±3%）；收盘价与分析日当天或前一交易日的新浪日 K 对照（±1%） | 全部「通过」；「需人工核对」要打开报告看一眼 |
| 耗时 | `seconds` | 记录；对照第 3 节 |
| token 与费用 | `tokens_by_model`、`cost`（按运行时刻判断高峰 / 非高峰） | 记录；DeepSeek 未区分缓存命中时按未命中计，偏保守 |
| 内存 | `container_memory_peak_mb` | 远低于 2048 |
| 数据完整度 | `missing_data_count` | 记录；对照第 3 节 |

准确性检查只覆盖能自动对照的几个数字，**不能代替阅读报告**——结论是否合理、引用的新闻是否真实，仍需人工判断。

## 5. 实测结果

| 测试 | 状态 | 结果 |
|---|---|---|
| DeepSeek 兼容性探测 | ⏳ 待执行（需要 `DEEPSEEK_API_KEY`） | |
| Qwen 兼容性探测 | ⏳ 待执行（需要 `DASHSCOPE_API_KEY`） | |
| DeepSeek 快速研究（600519） | ⏳ 待执行 | |
| DeepSeek 深度研究（600519） | ⏳ 待执行 | |
| Qwen 备用研究（600519） | ⏳ 待执行 | |
| 测试脚本自身 | ✅ 已验证 | 用 OpenAI gpt-5.4-mini 跑 `probe`：三项通过；费用计算与数字提取 9 个离线测试通过；准确性检查对 002371 报告 4 项通过 |
