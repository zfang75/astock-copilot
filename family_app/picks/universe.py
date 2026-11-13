"""每日关注的候选范围：市值前 1500 的 A 股 + 每家最新一期业绩。所有家人共用，一天取一次。

数据源（2026-11-13 在香港服务器实测）：
- 东方财富数据中心「估值分析」``RPT_VALUEANALYSIS_DET``：按交易日给收盘价、PE(TTM)、PB、总市值、行业板块。
  ⚠️ ``columns=ALL`` 会返回「服务器繁忙」，必须列出字段；每页 500 条，按市值降序取 3 页；连同业绩整次约 65 秒（节流 1 秒/次）。
- 东方财富数据中心「业绩报表」``RPT_LICO_FN_CPD``：``ISNEW="1"`` 是每家最新一期（ROE、营收 / 净利同比）。
  按候选代码分批查（每批 100），不全量翻页（ISNEW 全量 1.1 万条，混有其他证券类型）。
- 东财 push2 的全市场行情 clist 在香港服务器上连续翻页会被拦（第 3 页起返回非 JSON），**不要改用它**。

请求走原项目的东财节流入口 ``a_stock._em_get``（CLAUDE.md：所有东财请求都要经过它）。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

SOURCE = "东方财富数据中心"
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
TOP_N = 1500
PAGE_SIZE = 500
PERF_BATCH = 100
VALUATION_COLUMNS = "SECURITY_CODE,SECURITY_NAME_ABBR,TRADE_DATE,CLOSE_PRICE,CHANGE_RATE,PE_TTM,PB_MRQ,TOTAL_MARKET_CAP,BOARD_NAME"
PERF_COLUMNS = "SECURITY_CODE,REPORTDATE,WEIGHTAVG_ROE,YSTZ,SJLTZ,XSMLL,NOTICE_DATE"


class UniverseError(RuntimeError):
    pass


def industry_label(name: str) -> str:
    """页面上显示的行业名：去掉东财标层级的「Ⅱ」「Ⅲ」（「白酒Ⅱ」→「白酒」）。

    只用于显示；筛选与保存仍用原名。2026-11-13 实测 120 个板块名去掉后互不重名。
    """
    return name.rstrip("ⅡⅢ").strip() or name


@dataclass(frozen=True)
class Stock:
    code: str
    name: str
    industry: str            # 东财行业板块名（如「白酒Ⅱ」），只用于展示与「关注方向」筛选
    price: float | None      # 收盘价（元）
    change_pct: float | None
    pe_ttm: float | None
    pb: float | None
    market_cap: float | None  # 元
    roe: float | None          # 加权 ROE（%），最新一期（可能是季度累计）
    revenue_yoy: float | None  # 营收同比（%）
    profit_yoy: float | None   # 归母净利润同比（%）
    report_date: str | None    # 最新一期报告期 YYYY-MM-DD


@dataclass(frozen=True)
class Universe:
    trade_date: str          # 估值数据对应的交易日
    fetched_at: str          # 北京时间 ISO
    stocks: tuple[Stock, ...] = field(default_factory=tuple)
    source: str = SOURCE

    def industries(self) -> list[str]:
        """按出现次数从多到少，供「关注方向」多选。"""
        counts: dict[str, int] = {}
        for s in self.stocks:
            if s.industry:
                counts[s.industry] = counts.get(s.industry, 0) + 1
        return sorted(counts, key=lambda k: (-counts[k], k))

    def to_json(self) -> str:
        return json.dumps({"trade_date": self.trade_date, "fetched_at": self.fetched_at, "source": self.source,
                           "stocks": [asdict(s) for s in self.stocks]}, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "Universe":
        d = json.loads(text)
        return cls(trade_date=d["trade_date"], fetched_at=d["fetched_at"], source=d.get("source", SOURCE),
                   stocks=tuple(Stock(**s) for s in d["stocks"]))


# ---------------------------------------------------------------------------
# 解析（纯函数，离线可测）
# ---------------------------------------------------------------------------


def _num(v) -> float | None:
    if v is None or v == "" or v == "-":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # NaN → None


def parse_valuation_rows(rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "").strip()
        if len(code) != 6 or not code.isdigit() or code in out:
            continue
        out[code] = {
            "code": code,
            "name": str(r.get("SECURITY_NAME_ABBR") or "").strip(),
            "industry": str(r.get("BOARD_NAME") or "").strip(),
            "price": _num(r.get("CLOSE_PRICE")),
            "change_pct": _num(r.get("CHANGE_RATE")),
            "pe_ttm": _num(r.get("PE_TTM")),
            "pb": _num(r.get("PB_MRQ")),
            "market_cap": _num(r.get("TOTAL_MARKET_CAP")),
        }
    return out


def parse_perf_rows(rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "").strip()
        rd = str(r.get("REPORTDATE") or "")[:10] or None
        prev = out.get(code)
        if prev and (prev["report_date"] or "") >= (rd or ""):
            continue  # 同一家多条时取最新一期
        out[code] = {"roe": _num(r.get("WEIGHTAVG_ROE")), "revenue_yoy": _num(r.get("YSTZ")),
                     "profit_yoy": _num(r.get("SJLTZ")), "report_date": rd}
    return out


def merge(valuation: dict[str, dict], perf: dict[str, dict]) -> tuple[Stock, ...]:
    empty = {"roe": None, "revenue_yoy": None, "profit_yoy": None, "report_date": None}
    return tuple(Stock(**v, **perf.get(code, empty)) for code, v in valuation.items())


# ---------------------------------------------------------------------------
# 取数
# ---------------------------------------------------------------------------

Getter = Callable[..., object]


def _dc(get: Getter, params: dict, retries: int = 2) -> dict:
    """数据中心一次查询；「服务器繁忙」/ 非 JSON / 连接问题间隔后重试。"""
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = get(DATACENTER_URL, params={"source": "WEB", "client": "WEB", **params}, timeout=30)
            d = resp.json()
            if d.get("success") and d.get("result") is not None:
                return d["result"]
            if d.get("code") == 9201:  # 「返回数据为空」：查不到，不是故障
                return {"data": [], "count": 0}
            last = UniverseError(f"数据中心返回失败：{d.get('code')} {d.get('message')}")
        except Exception as e:  # noqa: BLE001
            last = e
        if attempt < retries:
            time.sleep(3)
    raise UniverseError(f"东方财富数据中心暂时取不到：{last}")


def latest_trade_date(get: Getter) -> str:
    res = _dc(get, {"reportName": "RPT_VALUEANALYSIS_DET", "columns": "TRADE_DATE", "pageNumber": 1,
                    "pageSize": 1, "sortColumns": "TRADE_DATE", "sortTypes": -1})
    rows = res.get("data") or []
    if not rows:
        raise UniverseError("估值数据为空")
    return str(rows[0]["TRADE_DATE"])[:10]


def fetch_universe(get: Getter | None = None, *, now: Callable[[], datetime] | None = None,
                   top_n: int = TOP_N) -> Universe:
    if get is None:
        from tradingagents.dataflows import a_stock

        get = a_stock._em_get
    if now is None:
        from family_app.market.session import beijing_now as now
    trade_date = latest_trade_date(get)
    rows: list[dict] = []
    for page in range(1, (top_n + PAGE_SIZE - 1) // PAGE_SIZE + 1):
        res = _dc(get, {"reportName": "RPT_VALUEANALYSIS_DET", "columns": VALUATION_COLUMNS, "pageNumber": page,
                        "pageSize": PAGE_SIZE, "filter": f"(TRADE_DATE='{trade_date}')",
                        "sortColumns": "TOTAL_MARKET_CAP", "sortTypes": -1})
        rows.extend(res.get("data") or [])
    valuation = parse_valuation_rows(rows[:top_n])
    if len(valuation) < top_n // 2:
        raise UniverseError(f"估值数据不完整：只取到 {len(valuation)} 只")

    perf_rows: list[dict] = []
    codes = list(valuation)
    for i in range(0, len(codes), PERF_BATCH):
        chunk = ",".join(f'"{c}"' for c in codes[i:i + PERF_BATCH])
        res = _dc(get, {"reportName": "RPT_LICO_FN_CPD", "columns": PERF_COLUMNS, "pageNumber": 1,
                        "pageSize": PERF_BATCH * 2, "filter": f'(ISNEW="1")(SECURITY_CODE in ({chunk}))'})
        perf_rows.extend(res.get("data") or [])
    return Universe(trade_date=trade_date, fetched_at=now().isoformat(timespec="seconds"),
                    stocks=merge(valuation, parse_perf_rows(perf_rows)))


# ---------------------------------------------------------------------------
# 磁盘缓存：服务重启后不用重新取
# ---------------------------------------------------------------------------


def cache_path(cache_dir: Path, trade_date: str) -> Path:
    date.fromisoformat(trade_date)  # 只接受合法日期，文件名不会被拼出路径
    return cache_dir / f"universe-{trade_date}.json"


def save_cached(cache_dir: Path, u: Universe) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_path(cache_dir, u.trade_date)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(u.to_json(), encoding="utf-8")
    tmp.replace(path)
    for old in sorted(cache_dir.glob("universe-*.json"))[:-5]:  # 只留最近 5 天
        old.unlink(missing_ok=True)


def load_latest_cached(cache_dir: Path) -> Universe | None:
    for path in sorted(cache_dir.glob("universe-*.json"), reverse=True):
        try:
            return Universe.from_json(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — 坏文件跳过
            logger.warning("每日关注缓存文件损坏，已跳过：%s", path.name)
    return None
