"""家庭版上线前的模型实测脚本（开发工具，不进镜像，不是产品功能）。

两种模式：

    # 兼容性探测：每个模型测普通对话、工具调用、结构化输出（很便宜）
    python scripts/family_benchmark.py probe --provider deepseek --models deepseek-flash,deepseek-v4-pro

    # 数据源连通性：服务器网络到各数据源是否可达、各要多久（不调用模型）
    python scripts/family_benchmark.py sources

    # 完整研究：对 600519 跑一次真实多智能体研究，记录耗时、token、费用、准确性、内存
    python scripts/family_benchmark.py research --provider deepseek --quick deepseek-flash --deep deepseek-v4-pro --label 深度

建议在容器里跑，内存数字才贴近服务器（见 docs/family_app/MODEL_TEST.md）。
结果写到 --out 目录下的 JSON，并在终端打印摘要。API Key 从 .env / 环境变量读取。

价格表来源（2026-11-12 查询，以官方控制台为准）：
- DeepSeek：https://api-docs.deepseek.com/quick_start/pricing （美元 / 百万 token，分高峰与非高峰）
- 阿里云百炼：https://help.aliyun.com/zh/model-studio/model-pricing （中国内地，人民币 / 百万 token，单次输入 ≤128K 档）
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# ---------------------------------------------------------------------------
# 价格（每百万 token）
# ---------------------------------------------------------------------------

# DeepSeek：hit=缓存命中输入，miss=未命中输入，out=输出；(非高峰, 高峰)
DEEPSEEK_PRICES = {
    "deepseek-flash": {"hit": (0.003, 0.006), "miss": (0.15, 0.30), "out": (0.60, 1.20)},
    "deepseek-v4-flash": {"hit": (0.003, 0.006), "miss": (0.15, 0.30), "out": (0.60, 1.20)},  # 旧名，按 Flash 计费
    "deepseek-v4-pro": {"hit": (0.022, 0.044), "miss": (0.66, 1.32), "out": (1.98, 3.96)},
}
# 人民币账户的价格（中文价格页 https://api-docs.deepseek.com/zh-cn/quick_start/pricing，2026-11-12 查询）
DEEPSEEK_PRICES_CNY = {
    "deepseek-flash": {"hit": (0.02, 0.04), "miss": (1.0, 2.0), "out": (4.0, 8.0)},
    "deepseek-v4-flash": {"hit": (0.02, 0.04), "miss": (1.0, 2.0), "out": (4.0, 8.0)},
    "deepseek-v4-pro": {"hit": (0.15, 0.30), "miss": (4.5, 9.0), "out": (13.5, 27.0)},
}
# 高峰：周一至周五 UTC 01:00–04:00、06:00–10:00，即北京时间 9:00–12:00、14:00–18:00（不含中国法定节假日）
DEEPSEEK_PEAK_HOURS_UTC = set(range(1, 4)) | set(range(6, 10))

# 百炼（中国内地）：(输入, 输出)；qwen-plus 输出按非思考模式
QWEN_PRICES_CNY = {
    "qwen-flash": (0.15, 1.5),
    "qwen3.5-flash": (0.2, 2.0),
    "qwen-plus": (0.8, 2.0),
    "qwen3.5-plus": (0.8, 4.8),
    "qwen3.6-plus": (2.0, 12.0),
}


def deepseek_is_peak(at: datetime) -> bool:
    at = at.astimezone(timezone.utc)
    return at.weekday() < 5 and at.hour in DEEPSEEK_PEAK_HOURS_UTC


def estimate_cost(provider: str, per_model: dict[str, dict], started: datetime,
                  deepseek_currency: str = "USD") -> dict[str, Any]:
    total, lines, currency, notes = 0.0, [], "", []
    for model, u in per_model.items():
        tin, tout, hit = u["input"], u["output"], u.get("cache_hit", 0)
        if provider == "deepseek" and model in DEEPSEEK_PRICES:
            table = DEEPSEEK_PRICES_CNY if deepseek_currency == "CNY" else DEEPSEEK_PRICES
            p = table[model]
            k = 1 if deepseek_is_peak(started) else 0
            cost = ((tin - hit) * p["miss"][k] + hit * p["hit"][k] + tout * p["out"][k]) / 1e6
            currency = deepseek_currency
            notes.append("高峰价" if k else "非高峰价")
        elif provider == "qwen" and model in QWEN_PRICES_CNY:
            pin, pout = QWEN_PRICES_CNY[model]
            cost = (tin * pin + tout * pout) / 1e6
            currency = "CNY"
        else:
            lines.append({"model": model, "cost": None, "note": "价格表里没有这个模型"})
            continue
        total += cost
        lines.append({"model": model, "cost": round(cost, 6)})
    return {"currency": currency, "total": round(total, 6), "by_model": lines, "notes": sorted(set(notes))}


# ---------------------------------------------------------------------------
# 按模型统计 token 的回调
# ---------------------------------------------------------------------------


def make_usage_handler():
    from langchain_core.callbacks import BaseCallbackHandler

    class PerModelUsage(BaseCallbackHandler):
        def __init__(self):
            self.by_run: dict[Any, str] = {}
            self.usage: dict[str, dict[str, int]] = {}

        def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
            params = kwargs.get("invocation_params") or {}
            self.by_run[run_id] = params.get("model") or params.get("model_name") or "unknown"

        def on_llm_end(self, response, *, run_id, **kwargs):
            model = self.by_run.pop(run_id, "unknown")
            u = self.usage.setdefault(model, {"calls": 0, "input": 0, "output": 0, "cache_hit": 0})
            u["calls"] += 1
            for gen_list in response.generations:
                for gen in gen_list:
                    meta = getattr(getattr(gen, "message", None), "usage_metadata", None) or {}
                    u["input"] += meta.get("input_tokens", 0)
                    u["output"] += meta.get("output_tokens", 0)
                    u["cache_hit"] += (meta.get("input_token_details") or {}).get("cache_read", 0) or 0
            tu = (response.llm_output or {}).get("token_usage") or {}
            if tu.get("prompt_cache_hit_tokens") and not u["cache_hit"]:
                u["cache_hit"] += tu["prompt_cache_hit_tokens"]

    return PerModelUsage()


class WarningCounter(logging.Handler):
    """统计结构化输出降级为自由文本的次数（tradingagents/agents/utils/structured.py 的警告）。"""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.fallbacks: list[str] = []

    def emit(self, record):
        msg = record.getMessage()
        if "falling back to free-text" in msg or "retrying once as free text" in msg:
            self.fallbacks.append(msg[:300])


# ---------------------------------------------------------------------------
# 兼容性探测
# ---------------------------------------------------------------------------


def probe(provider: str, models: list[str], base_url: str | None, thinking: str | None = None) -> list[dict]:
    from langchain_core.tools import tool

    from tradingagents.agents.schemas import PortfolioDecision, render_pm_decision
    from tradingagents.agents.utils.rating import parse_rating
    from tradingagents.agents.utils.structured import bind_structured, invoke_structured_or_freetext
    from tradingagents.llm_clients.factory import create_llm_client

    @tool
    def get_stock_price(ticker: str) -> str:
        """查询 A 股股票的最新价格。ticker 是 6 位代码。"""
        return f"{ticker} 最新价 1400.00 元"

    counter = WarningCounter()
    logging.getLogger("tradingagents").addHandler(counter)
    results = []
    for model in models:
        row: dict[str, Any] = {"model": model}
        try:
            extra = {"extra_body": {"thinking": {"type": thinking}}} if thinking else {}
            llm = create_llm_client(provider, model, base_url, **extra).get_llm()
            row["thinking"] = thinking or "默认"
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            results.append(row)
            continue

        t = time.time()
        try:
            r = llm.invoke("用一句话介绍贵州茅台这家公司。")
            row["chat"] = {"ok": bool(str(r.content).strip()), "seconds": round(time.time() - t, 1),
                           "sample": str(r.content)[:80]}
        except Exception as e:
            row["chat"] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}

        t = time.time()
        try:
            r = llm.bind_tools([get_stock_price]).invoke("请调用工具查询 600519 的最新价格。")
            calls = getattr(r, "tool_calls", []) or []
            row["tool_call"] = {"ok": bool(calls) and calls[0]["name"] == "get_stock_price",
                                "args": calls[0]["args"] if calls else None, "seconds": round(time.time() - t, 1)}
        except Exception as e:
            row["tool_call"] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}

        before = len(counter.fallbacks)
        t = time.time()
        try:
            structured = bind_structured(llm, PortfolioDecision, "probe")
            prompt = (
                "你是投资组合经理。根据以下多空辩论给出最终研究意见：多头认为品牌护城河强、现金流好；"
                "空头认为估值不便宜、短期动能转弱。请给出评级（Buy/Overweight/Hold/Underweight/Sell）、"
                "执行摘要和投资逻辑，用中文。"
            )
            text = invoke_structured_or_freetext(structured, llm, prompt, render_pm_decision, "probe")
            row["structured"] = {
                "ok": len(counter.fallbacks) == before,
                "fell_back_to_free_text": len(counter.fallbacks) > before,
                "has_rating_header": "**Rating**:" in text,
                "parsed_rating": parse_rating(text),
                "seconds": round(time.time() - t, 1),
                "fallback_reason": counter.fallbacks[before:][:1],
            }
        except Exception as e:
            row["structured"] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
        results.append(row)
    return results


# ---------------------------------------------------------------------------
# 完整研究
# ---------------------------------------------------------------------------


_DATE_LIKE = re.compile(r"(?:19|20)\d{2}[-/年.]\d{1,2}(?:[-/月.]\d{1,2}日?)?")


def price_after(label: str, text: str, window: int = 40) -> float | None:
    """标签后面第一个「不是日期一部分」的数。

    报告常写成「最新收盘价（2026-11-11）：1402.30」，只取第一个数字会把 2026 当成价格。
    """
    for m in re.finditer(re.escape(label), text or ""):
        tail = text[m.end(): m.end() + window]
        tail = _DATE_LIKE.sub(" ", tail)
        tail = re.sub(r"\d{1,2}[-/]\d{1,2}", " ", tail)  # 去掉剩下的 11-11 这类月日
        n = re.search(r"([0-9]+(?:\.[0-9]+)?)", tail)
        if n:
            return float(n.group(1))
    return None


def _first_number(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def accuracy_checks(engine: dict, code: str) -> list[dict]:
    """把报告里引用的关键数字和数据源对照。找不到数字时标记为「需人工核对」，不算通过。"""
    from tradingagents.dataflows.a_stock import _sina_kline_fallback, _tencent_quote

    checks = []
    q = _tencent_quote([code]).get(code, {})
    fund, market = engine.get("fundamentals_report", ""), engine.get("market_report", "")

    def check(name, reported, actual, tol):
        if reported is None or not actual:
            checks.append({"check": name, "result": "需人工核对", "reported": reported, "source": actual})
        else:
            ok = abs(reported - actual) / abs(actual) <= tol
            checks.append({"check": name, "result": "通过" if ok else "不一致", "reported": reported,
                           "source": actual, "tolerance": f"{tol:.0%}"})

    check("PE（TTM）", _first_number(r"PE\s*[（(]?\s*TTM\s*[）)]?[^0-9\-]{0,15}([0-9]+(?:\.[0-9]+)?)", fund),
          q.get("pe_ttm"), 0.03)
    check("总市值（亿元）", _first_number(r"总市值[^0-9]{0,15}([0-9][0-9,]*(?:\.[0-9]+)?)\s*亿", fund),
          q.get("mcap_yi"), 0.03)
    # 收盘价要和「报告当时能看到的」K 线对照：盘中研究时日 K 只到前一交易日，
    # 拿现在最新一根比会误判。取分析日当天及之前最近两个交易日的收盘价，任一吻合即通过。
    reported_close = price_after("收盘价", market)
    try:
        import pandas as pd

        df = _sina_kline_fallback(code)
        df = df[df["Date"] <= pd.to_datetime(engine.get("trade_date") or "2100-01-01")].tail(2)
        candidates = [(str(d.date()), float(c)) for d, c in zip(df["Date"], df["Close"])]
    except Exception:
        candidates = []
    if reported_close is None or not candidates:
        checks.append({"check": "最新收盘价", "result": "需人工核对", "reported": reported_close, "source": candidates})
    else:
        # 取最接近的那一天（两天的价格可能都在 1% 以内）
        best_date, best_close = min(candidates, key=lambda dc: abs(reported_close - dc[1]))
        ok = abs(reported_close - best_close) / best_close <= 0.01
        checks.append({"check": "最新收盘价", "result": "通过" if ok else "不一致", "reported": reported_close,
                       "source": candidates, "matched_date": best_date if ok else None, "tolerance": "1%"})
    checks.append({"check": "报告提及股票代码", "result": "通过" if code in engine.get("final_trade_decision", "") + fund else "不一致"})
    return checks


def deepseek_balance() -> dict | None:
    """DeepSeek 账户余额（免费接口），用来记录实际扣费。"""
    import requests

    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        return None
    try:
        r = requests.get("https://api.deepseek.com/user/balance", headers={"Authorization": f"Bearer {key}"}, timeout=15)
        info = (r.json().get("balance_infos") or [{}])[0]
        return {"currency": info.get("currency"), "total": float(info.get("total_balance"))}
    except Exception:
        return None


def research(provider: str, quick: str, deep: str, code: str, base_url: str | None, label: str,
             quick_thinking: str | None = None, deep_thinking: str | None = None,
             research_mode: str = "deep") -> dict:
    from family_app.database import repositories as repo
    from family_app.database.session import Database
    from family_app.research.config import ModelChoice
    from family_app.research.runner import ResearchRunner, default_engine_factory
    from family_app.settings import load_settings
    from tradingagents.agents.utils.rating import parse_rating

    counter = WarningCounter()
    logging.getLogger("tradingagents").addHandler(counter)
    usage = make_usage_handler()

    tmp = Path(tempfile.mkdtemp(prefix="family-bench-"))
    settings = load_settings(env={"FAMILY_DATA_DIR": str(tmp)})
    db = Database.from_settings(settings)
    db.create_all()
    with db.session() as s:
        uid = repo.create_user(s, username="bench", display_name="测试", password_hash="x").id

    os.environ["FAMILY_DAILY_RESEARCH_LIMIT"] = "100"
    runner = ResearchRunner(
        db, settings, models=ModelChoice(provider, deep, quick, base_url, quick_thinking, deep_thinking),
        start_worker=False,
        engine_factory=lambda cfg, cb: default_engine_factory(cfg, list(cb) + [usage]),
    )
    balance_before = deepseek_balance() if provider == "deepseek" else None
    started = datetime.now(timezone.utc)
    t = time.time()
    job = runner.submit(uid, code, mode=research_mode)
    runner.run_job(job)
    seconds = round(time.time() - t, 1)

    with db.session() as s:
        r = repo.get_report(s, uid, job.report_id)
        stored = repo.report_state(r) or {}
    engine = stored.get("engine") or {}
    out: dict[str, Any] = {
        "label": label, "provider": provider, "quick_model": quick, "deep_model": deep, "code": code,
        "research_mode": research_mode,
        "quick_thinking": quick_thinking or "默认", "deep_thinking": deep_thinking or "默认",
        "skip_mootdx": os.environ.get("FAMILY_SKIP_MOOTDX") == "1",
        "started_utc": started.isoformat(), "seconds": seconds, "status": r.status,
        "error": r.error_message, "rating": r.rating,
        "rating_reparsed": parse_rating(engine.get("final_trade_decision", "")) if engine else None,
        "missing_data_count": r.missing_data_count,
        "stats": (stored.get("meta") or {}).get("stats"),
        "tokens_by_model": usage.usage,
        "structured_fallbacks": counter.fallbacks,
        "cost_estimate": estimate_cost(provider, usage.usage, started,
                                       (balance_before or {}).get("currency") or "USD"),
    }
    if balance_before:
        time.sleep(5)  # 扣费可能稍有延迟
        after = deepseek_balance()
        if after:
            out["actual_charge"] = {"currency": after["currency"],
                                    "amount": round(balance_before["total"] - after["total"], 4),
                                    "balance_after": after["total"],
                                    "note": "账户余额差；若同一时间有别的调用，会一并计入"}
    if engine:
        out["accuracy"] = accuracy_checks(engine, code)
        out["final_decision_head"] = engine.get("final_trade_decision", "")[:600]
        out["engine_state"] = engine  # 完整报告，供人工核对
    for f in ("/sys/fs/cgroup/memory.peak", "/sys/fs/cgroup/memory/memory.max_usage_in_bytes"):
        if os.path.exists(f):
            out["container_memory_peak_mb"] = round(int(open(f).read().strip()) / 2**20)
            break
    try:
        import resource

        out["process_max_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    except ImportError:
        pass
    return out


def sources(code: str) -> list[dict]:
    """服务器网络到各数据源的连通性与耗时。只读公开行情，不调用模型。"""
    from family_app.market.industry import fetch_em_industry
    from family_app.market.quotes import fetch_sina_last_close, fetch_tencent_text
    from tradingagents.dataflows import a_stock

    from datetime import timedelta

    now = datetime.now(timezone.utc)
    today, two_weeks_ago = now.strftime("%Y-%m-%d"), (now - timedelta(days=14)).strftime("%Y-%m-%d")
    checks = [
        ("腾讯行情（持仓计价）", lambda: bool(fetch_tencent_text([code]).strip())),
        ("新浪日K（兜底）", lambda: fetch_sina_last_close(code) is not None),
        ("东财行业分类", lambda: bool(fetch_em_industry([code]))),
        ("东财个股新闻", lambda: "Error" not in a_stock.get_news(code, today, today)[:200]),
        ("通达信 mootdx（K线主源，TCP 7709）", lambda: "mootdx" in a_stock.get_stock_data(code, two_weeks_ago, today)),
        ("财联社快讯", lambda: "失败" not in a_stock.get_global_news(today)[:300] and "Error" not in a_stock.get_global_news(today)[:300]),
        ("同花顺一致预期", lambda: "Error" not in a_stock.get_profit_forecast(code, today)[:200]),
    ]
    out = []
    for name, fn in checks:
        t = time.time()
        try:
            ok = bool(fn())
            err = ""
        except Exception as e:
            ok, err = False, f"{type(e).__name__}: {str(e)[:160]}"
        out.append({"source": name, "ok": ok, "seconds": round(time.time() - t, 1), "error": err})
    return out


def main(argv: list[str] | None = None) -> int:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)
    p1 = sub.add_parser("probe")
    p1.add_argument("--provider", required=True)
    p1.add_argument("--models", required=True)
    p1.add_argument("--thinking", choices=["enabled", "disabled"], default=None)
    p3 = sub.add_parser("sources")
    p3.add_argument("--code", default="600519")
    p3.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "family-bench-results"))
    p2 = sub.add_parser("research")
    p2.add_argument("--provider", required=True)
    p2.add_argument("--quick", required=True)
    p2.add_argument("--deep", required=True)
    p2.add_argument("--code", default="600519")
    p2.add_argument("--label", default="")
    p2.add_argument("--quick-thinking", choices=["enabled", "disabled"], default=None)
    p2.add_argument("--deep-thinking", choices=["enabled", "disabled"], default=None)
    p2.add_argument("--skip-mootdx", action="store_true", help="跳过通达信探测（等同 FAMILY_SKIP_MOOTDX=1）")
    p2.add_argument("--research-mode", choices=["quick", "deep"], default="deep", help="简单 / 深度分析")
    for p in (p1, p2):
        p.add_argument("--base-url", default=os.environ.get("BACKEND_URL") or None)
        p.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "family-bench-results"))
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    if args.mode == "sources":
        result = {"mode": "sources", "results": sources(args.code)}
        args.provider = "network"
    elif args.mode == "probe":
        result = {"mode": "probe", "provider": args.provider,
                  "results": probe(args.provider, args.models.split(","), args.base_url, args.thinking)}
    else:
        if args.skip_mootdx:
            os.environ["FAMILY_SKIP_MOOTDX"] = "1"
        result = {"mode": "research", **research(args.provider, args.quick, args.deep, args.code, args.base_url,
                                                 args.label, args.quick_thinking, args.deep_thinking, args.research_mode)}
    path = out_dir / f"{args.mode}-{args.provider}-{stamp}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"\n结果已保存：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
