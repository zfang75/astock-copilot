"""大师视角用的资料包：近 5 年年报指标、5 年市盈率、公司简介、主营构成、股东与高管变动。

数据源（2026-11-15 在香港服务器实测，600519 / 600036 / 601318 / 300750 / 688981 都能取到）：
- 东财数据中心 ``RPT_LICO_FN_CPD``（ROE、毛利率、营收 / 净利及同比）、``RPT_DMSK_FN_INCOME``（扣非净利）、
  ``RPT_DMSK_FN_CASHFLOW``（经营现金流）、``RPT_DMSK_FN_BALANCE``（资产负债率）。
  ⚠️ 资产负债表没有商誉字段（请求 ``GOODWILL`` 返回 9501），所以「避免愚蠢」看扣非净利而不看商誉减值。
  银行、保险没有毛利率（``XSMLL`` 为空）。
- ``RPT_VALUEANALYSIS_DET``：逐日 PE(TTM)，5 年约 1200 条，每页 500。
- 东财 F10 ``emweb.securities.eastmoney.com/PC_HSF10/CompanySurvey/PageAjax``：公司简介、经营范围、EM2016 行业、董事长。
- 东财 ``datacenter.eastmoney.com/securities`` 的 ``RPT_F10_FN_MAINOP``：主营构成（按产品 / 行业 / 地区）。
- 股东户数、增减持、董监高变动：原项目 ``a_stock._em_shareholder_summary``（同为东财数据中心）。

全部经原项目的东财节流入口 ``_em_get``（共约 13 次请求，实测 26～39 秒）。每一段单独容错，取不到的记进 ``missing``，不让整份资料失败。
这些数据都是**获取时最新**的，不做历史时点截断（不用于回测，页面上注明获取时间）。
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Callable

logger = logging.getLogger(__name__)

DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
SECURITIES_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
F10_URL = "https://emweb.securities.eastmoney.com/PC_HSF10/CompanySurvey/PageAjax"
SOURCE = "东方财富"
YEARS = 5
PE_PAGE = 500
MAX_PROFILE_CHARS = 1500
MAX_HOLDERS_CHARS = 3000

Getter = Callable[..., object]


@dataclass(frozen=True)
class Year:
    year: int
    roe: float | None = None            # 加权 ROE（%）
    gross_margin: float | None = None   # 销售毛利率（%）
    revenue: float | None = None        # 营业总收入（元）
    revenue_yoy: float | None = None
    net_profit: float | None = None     # 归母净利润（元）
    profit_yoy: float | None = None
    deduct_profit: float | None = None  # 扣非归母净利润（元）
    op_cash: float | None = None        # 经营活动现金流净额（元）
    debt_ratio: float | None = None     # 资产负债率（%）


@dataclass(frozen=True)
class Pack:
    code: str
    name: str = ""
    em2016: str = ""                    # 如「食品饮料-饮料-白酒」
    profile: str = ""
    business_scope: str = ""
    chairman: str = ""
    main_business: tuple[tuple[str, float], ...] = ()   # (项目, 占营收比例 0~1)
    main_business_period: str = ""
    years: tuple[Year, ...] = ()        # 新 → 旧
    pe_now: float | None = None
    pe_date: str = ""
    pe_history: tuple[float, ...] = ()  # 近 5 年逐日 PE(TTM)，只含正值
    pe_days: int = 0                    # 近 5 年有估值记录的交易日数（含亏损、PE 为负的日子）
    holders_text: str = ""
    missing: tuple[str, ...] = ()
    fetched_at: str = ""
    source: str = SOURCE

    @property
    def is_financial(self) -> bool:
        """银行、保险、证券：负债率、毛利率、经营现金流的常规口径不适用。"""
        return self.em2016.startswith("金融")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Pack":
        d = dict(d)
        d["years"] = tuple(Year(**y) for y in d.get("years") or ())
        d["main_business"] = tuple((str(a), float(b)) for a, b in d.get("main_business") or ())
        d["pe_history"] = tuple(d.get("pe_history") or ())
        d["missing"] = tuple(d.get("missing") or ())
        return cls(**d)


class PackError(RuntimeError):
    pass


def _num(v) -> float | None:
    if v is None or v == "" or v == "-":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _query(get: Getter, url: str, params: dict, retries: int = 1) -> list[dict]:
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            d = get(url, params={"source": "WEB", "client": "WEB", **params}, timeout=20).json()
            if d.get("success") and d.get("result") is not None:
                return list(d["result"].get("data") or [])
            if d.get("code") == 9201:  # 返回数据为空
                return []
            last = PackError(f"{d.get('code')} {d.get('message')}")
        except Exception as e:  # noqa: BLE001
            last = e
        if attempt < retries:
            time.sleep(2)
    raise PackError(str(last))


# ---------------------------------------------------------------------------
# 解析（纯函数）
# ---------------------------------------------------------------------------


def _year_of(row: dict, key: str) -> int | None:
    s = str(row.get(key) or "")
    return int(s[:4]) if s[:4].isdigit() and s[5:10] == "12-31" else None


def parse_years(perf: list[dict], income: list[dict], cash: list[dict], balance: list[dict],
                limit: int = YEARS) -> tuple[Year, ...]:
    by_year: dict[int, dict] = {}
    for r in perf:
        y = _year_of(r, "REPORTDATE")
        if y is not None:
            by_year.setdefault(y, {}).update(
                roe=_num(r.get("WEIGHTAVG_ROE")), gross_margin=_num(r.get("XSMLL")),
                revenue=_num(r.get("TOTAL_OPERATE_INCOME")), revenue_yoy=_num(r.get("YSTZ")),
                net_profit=_num(r.get("PARENT_NETPROFIT")), profit_yoy=_num(r.get("SJLTZ")))
    for rows, fields in ((income, {"deduct_profit": "DEDUCT_PARENT_NETPROFIT", "net_profit": "PARENT_NETPROFIT"}),
                         (cash, {"op_cash": "NETCASH_OPERATE"}),
                         (balance, {"debt_ratio": "DEBT_ASSET_RATIO"})):
        for r in rows:
            y = _year_of(r, "REPORT_DATE")
            if y is None:
                continue
            cur = by_year.setdefault(y, {})
            for name, col in fields.items():
                v = _num(r.get(col))
                if v is not None and cur.get(name) is None:
                    cur[name] = v
    years = sorted(by_year, reverse=True)[:limit]
    return tuple(Year(year=y, **by_year[y]) for y in years)


def parse_main_business(rows: list[dict], top: int = 6) -> tuple[tuple[tuple[str, float], ...], str]:
    """最新一期的主营构成：优先「按产品」（MAINOP_TYPE=2），没有再用「按行业」（1）。"""
    if not rows:
        return (), ""
    latest = max(str(r.get("REPORT_DATE") or "") for r in rows)
    current = [r for r in rows if str(r.get("REPORT_DATE") or "") == latest]
    for kind in ("2", "1", "3"):
        items = [r for r in current if str(r.get("MAINOP_TYPE")) == kind and _num(r.get("MBI_RATIO")) is not None]
        if items:
            items.sort(key=lambda r: -_num(r["MBI_RATIO"]))
            period = str(items[0].get("REPORT_NAME") or latest[:10])
            return tuple((str(r.get("ITEM_NAME") or "").strip(), round(_num(r["MBI_RATIO"]), 4))
                         for r in items[:top]), period
    return (), ""


def parse_pe(rows: list[dict]) -> tuple[float | None, str, tuple[float, ...], str, int]:
    """(当前 PE, 日期, 正值历史, 名称, 有记录的天数)。rows 按日期新 → 旧。"""
    if not rows:
        return None, "", (), "", 0
    now = _num(rows[0].get("PE_TTM"))
    hist = tuple(v for r in rows if (v := _num(r.get("PE_TTM"))) is not None and v > 0)
    days = sum(1 for r in rows if _num(r.get("PE_TTM")) is not None)
    return now, str(rows[0].get("TRADE_DATE") or "")[:10], hist, str(rows[0].get("SECURITY_NAME_ABBR") or ""), days


def _clean(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit] + "……"


# ---------------------------------------------------------------------------
# 取数
# ---------------------------------------------------------------------------


def fetch_pack(code: str, *, get: Getter | None = None, holders: Callable[[str], str] | None = None,
               now: Callable[[], datetime] | None = None) -> Pack:
    if get is None or holders is None:
        from tradingagents.dataflows import a_stock

        get = get or a_stock._em_get
        holders = holders or a_stock._em_shareholder_summary
    if now is None:
        from family_app.market.session import beijing_now as now
    t = now()
    missing: list[str] = []
    years_in = ",".join(f"'{y}-12-31'" for y in range(t.year - 1, t.year - YEARS - 2, -1))
    exch = "SH" if code.startswith("6") else "SZ"

    def part(label: str, fn):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 — 单段失败不影响其它段
            logger.warning("大师视角资料「%s」取数失败：%s", label, type(e).__name__)
            missing.append(label)
            return None

    def dc(report: str, cols: str, date_col: str):
        return lambda: _query(get, DATACENTER_URL, {
            "reportName": report, "columns": cols, "pageNumber": 1, "pageSize": 20,
            "filter": f'(SECURITY_CODE="{code}")({date_col} in ({years_in}))'})

    perf = part("近 5 年业绩", dc("RPT_LICO_FN_CPD",
                "SECURITY_CODE,REPORTDATE,WEIGHTAVG_ROE,XSMLL,YSTZ,SJLTZ,PARENT_NETPROFIT,TOTAL_OPERATE_INCOME",
                "REPORTDATE")) or []
    income = part("扣非净利润", dc("RPT_DMSK_FN_INCOME", "SECURITY_CODE,REPORT_DATE,PARENT_NETPROFIT,DEDUCT_PARENT_NETPROFIT",
                  "REPORT_DATE")) or []
    cash = part("经营现金流", dc("RPT_DMSK_FN_CASHFLOW", "SECURITY_CODE,REPORT_DATE,NETCASH_OPERATE", "REPORT_DATE")) or []
    balance = part("资产负债率", dc("RPT_DMSK_FN_BALANCE", "SECURITY_CODE,REPORT_DATE,DEBT_ASSET_RATIO", "REPORT_DATE")) or []

    def pe_rows():
        since = (t - timedelta(days=365 * YEARS)).date().isoformat()
        rows: list[dict] = []
        for page in range(1, 4):
            batch = _query(get, DATACENTER_URL, {
                "reportName": "RPT_VALUEANALYSIS_DET", "columns": "TRADE_DATE,PE_TTM,SECURITY_NAME_ABBR",
                "filter": f"(SECURITY_CODE=\"{code}\")(TRADE_DATE>='{since}')", "sortColumns": "TRADE_DATE",
                "sortTypes": -1, "pageSize": PE_PAGE, "pageNumber": page})
            rows.extend(batch)
            if len(batch) < PE_PAGE:
                break
        return rows

    pe_now, pe_date, pe_hist, name, pe_days = parse_pe(part("5 年市盈率", pe_rows) or [])

    def survey():
        d = get(F10_URL, params={"code": f"{exch}{code}"}, timeout=20).json()
        rows = d.get("jbzl") or []
        if not rows:
            raise PackError("公司资料为空")
        return rows[0]

    info = part("公司简介", survey) or {}
    mainop = part("主营构成", lambda: _query(get, SECURITIES_URL, {
        "reportName": "RPT_F10_FN_MAINOP", "columns": "ALL", "filter": f'(SECUCODE="{code}.{exch}")',
        "sortColumns": "REPORT_DATE,RANK", "sortTypes": "-1,1", "pageSize": 30, "pageNumber": 1})) or []
    main_business, period = parse_main_business(mainop)
    holders_text = part("股东与高管变动", lambda: holders(code)) or ""

    years = parse_years(perf, income, cash, balance)
    if not years and pe_now is None and not info:
        raise PackError("财务、估值和公司资料都没有取到")
    return Pack(
        code=code,
        name=str(info.get("SECURITY_NAME_ABBR") or name or ""),
        em2016=str(info.get("EM2016") or ""),
        profile=_clean(info.get("ORG_PROFILE"), MAX_PROFILE_CHARS),
        business_scope=_clean(info.get("BUSINESS_SCOPE"), 300),
        chairman=str(info.get("CHAIRMAN") or ""),
        main_business=main_business,
        main_business_period=period,
        years=years,
        pe_now=pe_now,
        pe_date=pe_date,
        pe_history=pe_hist,
        pe_days=pe_days,
        holders_text=holders_text[:MAX_HOLDERS_CHARS],
        missing=tuple(missing),
        fetched_at=t.isoformat(timespec="seconds"),
    )
