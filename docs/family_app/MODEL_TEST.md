# 家投研 AI · 模型兼容性与实测记录

> 更新：2026-11-12。**DeepSeek 已完成真实实测**（第 5 节），**提速配置实测见第 6 节**。Qwen 尚未测试：`.env` 里没有 `DASHSCOPE_API_KEY`。
> 实测在本机（芝加哥网络）的 Docker 容器里进行，网站容器同样的 2 GB 内存上限生效。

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
2. **DeepSeek 当前的 Flash 模型 ID `deepseek-flash`（V4.1 Flash，2026-09-10 起）原先不在能力表里**。
   **实测确认**：未登记时发送 `tool_choice`，API 返回 400「Thinking mode does not support this tool_choice」，
   结构化输出全部退回自由文本。`/models` 已只列出 `deepseek-flash` 与 `deepseek-v4-pro`（旧名 `deepseek-v4-flash`
   只是临时转发）。已按原项目「实测后再登记」的规则登记为 V4 思考模型，登记后实测通过（提交 `4b9ad02`）。
3. **Qwen 的 API Key 按区域绑定**，非北京区域的 key 要设 `BACKEND_URL`（见 `DEPLOY.md` 第 1 节）。

## 2. 价格（2026-11-12 查询，以官方控制台为准）

**DeepSeek 人民币账户**（元 / 百万 token，<https://api-docs.deepseek.com/zh-cn/quick_start/pricing>）。忙时：北京时间周一至周五 9:00–12:00、14:00–18:00（不含法定节假日）；闲时为忙时的一半。

| 模型 | 输入·缓存命中（闲时 / 忙时） | 输入·未命中 | 输出 |
|---|---|---|---|
| `deepseek-flash` | 0.02 / 0.04 | 1 / 2 | 4 / 8 |
| `deepseek-v4-pro` | 0.15 / 0.30 | 4.5 / 9.0 | 13.5 / 27.0 |

**DeepSeek 美元账户**（美元 / 百万 token，<https://api-docs.deepseek.com/quick_start/pricing>）。高峰：周一至周五 UTC 01:00–04:00、06:00–10:00；非高峰为高峰的一半。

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
$B research --provider deepseek --quick deepseek-flash --deep deepseek-v4-pro --quick-thinking disabled --skip-mootdx --label 提速 --out /data/bench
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

## 5. 实测结果（2026-11-12，北京时间 16:48–17:32，均为 DeepSeek 忙时）

### 兼容性探测

| 模型 | 普通对话 | 工具调用 | 结构化输出 |
|---|---|---|---|
| `deepseek-flash`（登记前） | ✅ 1.8 秒 | ✅ 1.1 秒 | ❌ 400 → 退回自由文本 |
| `deepseek-flash`（登记后） | ✅ | ✅ | ✅ 8.1 秒，评级可解析 |
| `deepseek-v4-flash`（旧名） | ✅ 1.8 秒 | ✅ 1.4 秒 | ✅ 7.9 秒 |
| `deepseek-v4-pro` | ✅ 5.5 秒 | ✅ 1.6 秒 | ✅ 13.7 秒 |
| `deepseek-flash`，**关闭思考** | ✅ 1.8 秒 | ✅ 1.6 秒 | ✅ 4.5 秒，评级可解析，未退回自由文本 |

### 600519 完整研究

| 指标 | 快速（Flash + Flash） | 深度（Flash + V4 Pro） |
|---|---|---|
| 状态 | 完成 | 完成 |
| 评级 | Underweight（偏谨慎），两次解析一致 | Underweight（偏谨慎），两次解析一致 |
| 结构化输出降级 | 0 次 | 0 次 |
| 耗时 | **1131 秒（约 19 分钟）** | **1242 秒（约 21 分钟）** |
| 模型调用 / 数据工具调用 | 34 / 54 | 35 / 57（其中 V4 Pro 2 次） |
| 输入 token（缓存命中） / 输出 token | 443,989（114,176） / 128,039 | 415,760（141,440） / 124,769 |
| **实际扣费（账户余额差）** | **1.06 元** | **2.12 元** |
| 按价格表估算 | 1.69 元 | 1.91 元 |
| 容器内存峰值 | 264 MB | 356 MB |
| 缺失数据 | 3 项 | 4 项 |
| PE（TTM） | ✅ 21.46 = 腾讯 21.46 | ✅ 21.46 = 腾讯 21.46 |
| 总市值 | ✅ 17,629.53 亿 = 腾讯 | ✅ 17,629.53 亿 = 腾讯 |
| 最新收盘价 | ⚠️ 未能自动核对（见下） | ✅ 1410.27 = 当日新浪收盘价 |
| 报告提及股票代码 | ✅ | ✅ |

**说明**

- 快速研究的收盘价检查是**测试脚本的错误**：报告写成「收盘价（2026-11-11）：…」，脚本把日期里的 2026 当成了价格。
  已修复并补测试；当时脚本没有保存完整报告，这一项无法事后补核。两份报告的估值数字均与数据源一致。
- 实际扣费以**余额差为准**。估算偏差来自缓存命中计价与扣费精度（余额显示到分）。闲时运行费用约减半。
- 每次研究约 3 分钟花在通达信探测上（芝加哥网络连不上 TCP 7709，见第 3 节）。香港服务器上若能直连，会缩短。

### 结论与建议

| 项目 | 结论 |
|---|---|
| 兼容性 | ✅ `deepseek-flash` + `deepseek-v4-pro` 可用于正式环境（`deepseek-flash` 需包含提交 `4b9ad02`） |
| 准确性 | ✅ 可自动核对的估值、市值、价格与数据源一致；结论与引用仍需人工阅读判断 |
| 费用 | 每次研究约 **1～2 元（忙时）**；配合每人每天 5 次的上限，单人每天最多约 10 元 |
| 资源 | ✅ 内存峰值 < 400 MB，2 核 4 GB 足够 |
| **耗时** | ⚠️ 默认配置约 20 分钟。原因是 DeepSeek 思考模式默认开启、强度 `high`（官方文档），调用与输出 token 都明显更多。
  **提速配置约 7 分钟，见第 6 节** |


## 6. 提速配置实测（2026-11-12，北京时间 17:51–17:58，DeepSeek 忙时）

配置：分析师这一档（`deepseek-flash`）关闭思考，决策这一档（`deepseek-v4-pro`，共 2 次调用）保持默认思考，跳过通达信探测。

```
FAMILY_DEEPSEEK_QUICK_THINKING=disabled
FAMILY_SKIP_MOOTDX=1
```

| 指标 | 默认（第 5 节「深度」） | **提速** |
|---|---|---|
| 状态 | 完成 | 完成 |
| 耗时 | 1242 秒（约 21 分钟） | **425 秒（约 7 分钟）** |
| 实际扣费（余额差） | 2.12 元 | **0.56 元** |
| 模型调用 / 数据工具调用 | 35 / 57 | 29 / 47 |
| 输入 / 输出 token | 415,760 / 124,769 | 298,596 / 47,386 |
| 结构化输出降级 | 0 次 | 0 次 |
| 评级 | Underweight（偏谨慎） | Hold（持有），两次解析一致 |
| PE（TTM）、总市值、最新收盘价、提及代码 | ✅ 全部通过 | ✅ 全部通过（收盘价 1410.27 = 当日新浪收盘价） |
| 缺失数据 | 4 项 | 5 项 |
| 容器内存峰值 | 356 MB | 217 MB |

**说明**

- 缺失数据中，股东 / 内部人数据两次都缺（只有通达信提供，本机网络连不上）。提速这次多出的是东财资金流：
  一次「连接被远端关闭」，随后重试正常，属于偶发网络问题，与思考模式无关。
- 评级不同不能归因于提速：同一配置两次运行的评级本来就可能不同，第 5 节两次默认运行也只是碰巧一致。
  单次对比只能说明提速配置能正常产出完整、可解析的报告。
- 报告中的数字可以追溯到数据工具的返回。需要人工留意的一处：新闻里的合同负债（较年初 80.07 亿降到 20.84 亿）
  与资产负债表数据（75.29 亿）口径不一致，辩论最后采信了新闻口径。这类判断仍需人工阅读。
- 跳过通达信只适合连不上它的网络。香港服务器要先跑 `sources`：能连上就不要设 `FAMILY_SKIP_MOOTDX`。

**建议**：正式环境使用提速配置。若觉得分析质量下降，去掉 `FAMILY_DEEPSEEK_QUICK_THINKING` 即恢复默认。

## 7. 香港服务器实测（2026-11-13，北京时间 13:54–14:11，150.109.118.238）

配置与第 6 节相同（`FAMILY_DEEPSEEK_QUICK_THINKING=disabled`、`FAMILY_SKIP_MOOTDX=1`），在生产容器里运行。

| 指标 | 快速（Flash + Flash） | 深度（Flash + V4 Pro，正式配置） |
|---|---|---|
| 状态 | 完成 | 完成 |
| 耗时 | 443 秒 | 498 秒 |
| 实际扣费（余额差） | 0.17 元（非高峰） | 1.53 元（高峰） |
| 模型调用 / 数据工具调用 | 29 / 43 | 33 / 52 |
| 结构化输出降级 | 0 次 | 0 次 |
| 评级 | Hold，两次解析一致 | Underweight，两次解析一致 |
| PE（TTM）、总市值、最新收盘价、提及代码 | ✅ 全部通过 | ✅ 全部通过 |
| 缺失数据 | 3 项：资金流 1、股东 2 | 5 项：资金流 3、股东 2 |
| 容器内存峰值 | 228 MB | 215 MB |

- 股东 / 内部人数据只有通达信提供，按配置跳过，属于预期缺失。
- **东财资金流**：同一天 12:45 在服务器上还正常；13:54 起资金流接口（push2 实时与 push2his 日级）
  对本服务器 IP 一律空响应（curl 52），换股票也一样，同主机的 K 线接口正常，芝加哥本机正常。
  判断为东财对该 IP 的限制，重试无法解决（`_em_get` 已加的单次重试只覆盖被静默关闭的长连接）。
  缺失会在报告的「数据没有取到」提示里列出。

| 待测 | 状态 |
|---|---|
| Qwen 兼容性探测与备用研究 | ⏳ 需要 `DASHSCOPE_API_KEY` |
| 东财资金流限制是否自动解除 | ⏳ 隔天复测 |

## 8. 简单 / 深度分析实测（2026-11-13）

| 指标 | 简单（本机，北京时间 17:02） | 深度（香港服务器，第 7 节） |
|---|---|---|
| 分析师 | 4 位：技术面、情绪与资金、新闻、基本面 | 7 位 |
| 决策模型 | `deepseek-flash`（关闭思考） | `deepseek-v4-pro` |
| 耗时 | 255 秒 | 498 秒 |
| 模型调用 / 数据工具调用 | 25 / 30 | 33 / 52 |
| 输入 / 输出 token | 228,547 / 32,901 | 362,123 / 55,681 |
| 估算费用（高峰价） | 0.56 元 | 1.20 元 |
| 结构化输出降级 | 0 次 | 0 次 |
| 评级 | Underweight，两次解析一致 | Underweight，两次解析一致 |
| PE（TTM）、总市值、最新收盘价、提及代码 | ✅ 全部通过 | ✅ 全部通过 |

- 简单模式的实际扣费（余额差 1.46 元）同时计入了服务器上并行的示例研究，不可用；以估算为准。
- 简单模式这次缺 3 项：东财个股资金流 2 次（本机这次也拿不到，与香港服务器相同现象）、行业对比 1 次（东财返回非 JSON，偶发）。

