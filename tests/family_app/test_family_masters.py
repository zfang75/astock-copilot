"""family_app.masters（投资大师视角）：原则清单、取数解析、量化条目、模型输出校验、服务与页面。全部离线。"""

import json
from datetime import date, datetime, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from family_app import quotas
from family_app.database import repositories as repo
from family_app.market.session import BEIJING
from family_app.masters import data, judge, quant
from family_app.masters.data import Pack, PackError, Year
from family_app.masters.principles import MASTERS, qual_items
from family_app.masters.service import MastersService
from family_app.ui import services as svc
from tests.family_app.test_family_ui import family, fake, logged_in, run_view, texts  # noqa: F401 — 夹具

NOW = datetime(2026, 11, 15, 10, 0, tzinfo=BEIJING)

# 2026-11-15 在香港服务器实测的贵州茅台年报数据（元 / %）
MOUTAI_YEARS = (
    Year(2025, 32.53, 91.18, 172054171890.91, -1.20, 82320067101.68, -4.53, 81000000000.0, 61522204989.35, 16.42),
    Year(2024, 36.02, 91.93, 174144069958.25, 15.66, 86228146421.62, 15.38, 86000000000.0, 92463692168.43, 19.04),
    Year(2023, 34.19, 91.96, 150560330316.45, 18.04, 74734071550.75, 19.16, 74000000000.0, 66593247721.09, 17.98),
    Year(2022, 30.26, 91.87, 127553959355.97, 16.53, 62717467870.12, 19.55, 62000000000.0, 36698595830.03, 19.47),
    Year(2021, 29.89, 91.54, 109464278563.89, 11.71, 52460144378.16, 12.34, 52000000000.0, 64028676147.37, 22.81),
)


def pack(**kw):
    base = dict(code="600519", name="贵州茅台", em2016="食品饮料-饮料-白酒", profile="主营茅台酒及系列酒。",
                chairman="张三", main_business=(("茅台酒", 0.862), ("系列酒", 0.137)), main_business_period="2026三季报",
                years=MOUTAI_YEARS, pe_now=90.0, pe_date="2026-11-13", pe_history=tuple(float(i) for i in range(1, 301)),
                holders_text="## 股东增减持\n  （近期没有股东增减持公告）", fetched_at="2026-11-15T10:00:00+08:00")
    base.update(kw)
    return Pack(**base)


# ---------------------------------------------------------------------------
# 原则清单
# ---------------------------------------------------------------------------


def test_principles_match_approved_list():
    assert [(m.key, m.name) for m in MASTERS] == [("buffett", "巴菲特"), ("duan", "段永平"), ("munger", "芒格")]
    assert [i.label for i in MASTERS[0].items] == ["长期盈利能力", "负债保守", "赚的是真钱", "护城河", "能力圈", "管理层", "价格与安全边际"]
    assert [i.label for i in MASTERS[1].items] == ["好生意", "好公司（本分）", "盈利稳定", "看得懂吗", "好价格", "不为清单"]
    assert [i.label for i in MASTERS[2].items] == ["反过来想", "质量优先", "激励机制", "太难的不碰", "避免愚蠢"]
    quant_keys = {(m.key, i.key) for m in MASTERS for i in m.items if i.kind == "quant"}
    assert quant_keys == set(quant.RULES)  # 每个 🔢 条目都有程序口径，反之亦然
    assert len(qual_items()) == 10
    for m in MASTERS:
        assert len({i.key for i in m.items}) == len(m.items)
        assert all(i.basis and i.question for i in m.items)


# ---------------------------------------------------------------------------
# 取数解析
# ---------------------------------------------------------------------------


def test_parse_years_merges_tables_and_keeps_newest_five():
    perf = [{"REPORTDATE": f"{y}-12-31 00:00:00", "WEIGHTAVG_ROE": y - 2000, "XSMLL": 50, "PARENT_NETPROFIT": 100}
            for y in range(2019, 2026)]
    perf.append({"REPORTDATE": "2025-09-30 00:00:00", "WEIGHTAVG_ROE": 99})  # 季报不算
    income = [{"REPORT_DATE": "2025-12-31 00:00:00", "DEDUCT_PARENT_NETPROFIT": 90, "PARENT_NETPROFIT": 999}]
    cash = [{"REPORT_DATE": "2024-12-31 00:00:00", "NETCASH_OPERATE": "-"},
            {"REPORT_DATE": "2023-12-31 00:00:00", "NETCASH_OPERATE": 120}]
    balance = [{"REPORT_DATE": "2025-12-31 00:00:00", "DEBT_ASSET_RATIO": 40.5}]
    ys = data.parse_years(perf, income, cash, balance)
    assert [y.year for y in ys] == [2025, 2024, 2023, 2022, 2021]
    assert ys[0].roe == 25 and ys[0].deduct_profit == 90 and ys[0].net_profit == 100  # 业绩表的净利优先
    assert ys[0].debt_ratio == 40.5 and ys[1].op_cash is None and ys[2].op_cash == 120


def test_parse_main_business_prefers_products_of_latest_period():
    rows = [
        {"REPORT_DATE": "2026-06-30", "REPORT_NAME": "2026中报", "MAINOP_TYPE": "2", "ITEM_NAME": "旧", "MBI_RATIO": 0.9},
        {"REPORT_DATE": "2026-09-30", "REPORT_NAME": "2026三季报", "MAINOP_TYPE": "3", "ITEM_NAME": "国内", "MBI_RATIO": 0.98},
        {"REPORT_DATE": "2026-09-30", "REPORT_NAME": "2026三季报", "MAINOP_TYPE": "2", "ITEM_NAME": "系列酒", "MBI_RATIO": 0.137195},
        {"REPORT_DATE": "2026-09-30", "REPORT_NAME": "2026三季报", "MAINOP_TYPE": "2", "ITEM_NAME": "茅台酒", "MBI_RATIO": 0.862219},
    ]
    assert data.parse_main_business(rows) == ((("茅台酒", 0.8622), ("系列酒", 0.1372)), "2026三季报")
    assert data.parse_main_business([]) == ((), "")


def test_parse_pe():
    rows = [{"TRADE_DATE": "2026-11-13 00:00:00", "PE_TTM": 21.8, "SECURITY_NAME_ABBR": "贵州茅台"},
            {"TRADE_DATE": "2026-11-12", "PE_TTM": -3}, {"TRADE_DATE": "2026-11-11", "PE_TTM": None},
            {"TRADE_DATE": "2026-11-10", "PE_TTM": 20.0}]
    assert data.parse_pe(rows) == (21.8, "2026-11-13", (21.8, 20.0), "贵州茅台", 3)


class Resp:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def ok(rows):
    return Resp({"success": True, "result": {"data": rows}})


class FakeGet:
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def __call__(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params)))
        name = params.get("reportName") or "F10"
        if name in self.fail:
            return Resp(ValueError("not json"))
        if url == data.F10_URL:
            assert params == {"code": "SH600519"}
            return Resp({"jbzl": [{"SECURITY_NAME_ABBR": "贵州茅台", "EM2016": "食品饮料-饮料-白酒",
                                   "ORG_PROFILE": "  主营茅台酒\n及系列酒。 ", "BUSINESS_SCOPE": "茅台酒生产", "CHAIRMAN": "张三"}]})
        if name == "RPT_VALUEANALYSIS_DET":
            assert "(TRADE_DATE>='2021-11-16')" in params["filter"]
            n = {1: 500, 2: 500, 3: 212}[params["pageNumber"]]
            return ok([{"TRADE_DATE": "2026-11-13", "PE_TTM": 21.8, "SECURITY_NAME_ABBR": "贵州茅台"}] * n)
        if name == "RPT_F10_FN_MAINOP":
            assert url == data.SECURITIES_URL and params["filter"] == '(SECUCODE="600519.SH")'
            return ok([{"REPORT_DATE": "2026-09-30", "REPORT_NAME": "2026三季报", "MAINOP_TYPE": "2",
                        "ITEM_NAME": "茅台酒", "MBI_RATIO": 0.86}])
        assert "(SECURITY_CODE=\"600519\")" in params["filter"]
        assert "'2025-12-31','2024-12-31','2023-12-31','2022-12-31','2021-12-31','2020-12-31'" in params["filter"]
        if name == "RPT_LICO_FN_CPD":
            return ok([{"REPORTDATE": "2025-12-31", "WEIGHTAVG_ROE": 32.53, "XSMLL": 91.2, "PARENT_NETPROFIT": 8.2e10}])
        if name == "RPT_DMSK_FN_INCOME":
            return Resp({"success": False, "code": 9201, "message": "返回数据为空"})
        if name == "RPT_DMSK_FN_CASHFLOW":
            return ok([{"REPORT_DATE": "2025-12-31", "NETCASH_OPERATE": 6.15e10}])
        if name == "RPT_DMSK_FN_BALANCE":
            return ok([{"REPORT_DATE": "2025-12-31", "DEBT_ASSET_RATIO": 16.4}])
        raise AssertionError(name)


def test_fetch_pack(monkeypatch):
    monkeypatch.setattr(data.time, "sleep", lambda s: None)
    get = FakeGet()
    p = data.fetch_pack("600519", get=get, holders=lambda c: f"股东资料 {c}", now=lambda: NOW)
    assert (p.name, p.em2016, p.profile, p.chairman) == ("贵州茅台", "食品饮料-饮料-白酒", "主营茅台酒 及系列酒。", "张三")
    assert p.years == (Year(2025, roe=32.53, gross_margin=91.2, net_profit=8.2e10, op_cash=6.15e10, debt_ratio=16.4),)
    assert p.pe_now == 21.8 and len(p.pe_history) == 1212 and p.pe_days == 1212 and p.pe_date == "2026-11-13"
    assert p.main_business == (("茅台酒", 0.86),) and p.holders_text == "股东资料 600519"
    assert p.missing == () and not p.is_financial and p.fetched_at == "2026-11-15T10:00:00+08:00"
    assert sum(1 for _, prm in get.calls if prm.get("reportName") == "RPT_VALUEANALYSIS_DET") == 3


def test_fetch_pack_records_missing_parts(monkeypatch):
    monkeypatch.setattr(data.time, "sleep", lambda s: None)

    def broken_holders(code):
        raise RuntimeError("down")

    p = data.fetch_pack("600519", get=FakeGet(fail={"RPT_DMSK_FN_BALANCE", "F10"}), holders=broken_holders,
                        now=lambda: NOW)
    assert p.missing == ("资产负债率", "公司简介", "股东与高管变动")
    assert p.years[0].debt_ratio is None and p.profile == "" and p.name == "贵州茅台"  # 名称从估值表补上


def test_fetch_pack_fails_when_nothing_comes_back(monkeypatch):
    monkeypatch.setattr(data.time, "sleep", lambda s: None)
    everything = {"RPT_LICO_FN_CPD", "RPT_DMSK_FN_INCOME", "RPT_DMSK_FN_CASHFLOW", "RPT_DMSK_FN_BALANCE",
                  "RPT_VALUEANALYSIS_DET", "F10", "RPT_F10_FN_MAINOP"}
    with pytest.raises(PackError):
        data.fetch_pack("600519", get=FakeGet(fail=everything), holders=lambda c: "", now=lambda: NOW)


def test_pack_json_roundtrip():
    p = pack()
    assert Pack.from_dict(json.loads(json.dumps(p.to_dict()))) == p


# ---------------------------------------------------------------------------
# 量化条目（预期值手算）
# ---------------------------------------------------------------------------


def test_moutai_quant_items():
    v = quant.evaluate(pack())
    assert v[("buffett", "roe")] == quant.Verdict(
        "ok", "近 5 年 ROE：32.5%、36.0%、34.2%、30.3%、29.9%（2025→2021 年报），每年都在 15% 以上")
    assert v[("buffett", "debt")] == quant.Verdict("ok", "2025 年报资产负债率 16.4%，在 50% 以下")
    # 经营现金流合计 3213.06 亿 / 净利润合计 3584.60 亿 = 89.6%
    assert v[("buffett", "cash")] == quant.Verdict("ok", "近 5 年经营现金流合计 3,213 亿，是净利润合计（3,585 亿）的 90%")
    assert v[("duan", "stable")] == quant.Verdict("ok", "近 5 年都盈利，毛利率 91.2%～92.0%，波动 0.8 个百分点")
    assert v[("munger", "quality")] == quant.Verdict("ok", "近 5 年平均 ROE 32.6%、平均毛利率 91.7%，两项都达标")
    assert v[("munger", "folly")] == quant.Verdict("ok", "近 5 年都盈利，扣非净利与净利润接近，现金流与利润基本匹配")


def years(**cols):
    n = len(next(iter(cols.values())))
    return tuple(Year(2025 - i, **{k: v[i] for k, v in cols.items()}) for i in range(n))


@pytest.mark.parametrize("roes, status", [
    ((15.0, 15.0, 15.0), "ok"),
    ((20.0, 20.0, 14.9), "partial"),     # 只差一年
    ((30.0, 10.0, 10.0), "partial"),     # 平均 16.7% 达标
    ((14.0, 14.0, 16.0), "fail"),        # 平均 14.7%
    ((14.0, 14.0, 20.0), "partial"),     # 平均 16%
    ((20.0, 20.0), "unknown"),           # 不足 3 年
])
def test_roe_rule(roes, status):
    assert quant.roe(pack(years=years(roe=roes))).status == status


@pytest.mark.parametrize("ratio, status", [(50.0, "ok"), (50.1, "partial"), (70.0, "partial"), (70.1, "fail")])
def test_debt_rule(ratio, status):
    assert quant.debt(pack(years=years(debt_ratio=(ratio,)))).status == status


def test_financial_companies_skip_balance_sheet_rules():
    bank = pack(em2016="金融-银行-股份制与城商行", years=years(roe=(14.5, 15.0, 16.0), debt_ratio=(90.2, 90, 90),
                                                         op_cash=(1, 1, 1), net_profit=(10, 10, 10)))
    assert quant.debt(bank).status == "unknown" and "不适用" in quant.debt(bank).evidence
    assert quant.cash(bank).status == "unknown"
    assert quant.stable(bank) == quant.Verdict("ok", "近 3 年都盈利（金融企业没有毛利率，只看是否盈利）")
    assert quant.quality(bank) == quant.Verdict("ok", "近 3 年平均 ROE 15.2%（金融企业没有毛利率，只看 ROE）")


@pytest.mark.parametrize("cash_, profit, status", [
    ((80, 80, 80), (100, 100, 100), "ok"),
    ((79, 79, 79), (100, 100, 100), "partial"),
    ((49, 49, 49), (100, 100, 100), "fail"),
    ((10, 10, 10), (-100, 50, 20), "fail"),   # 合计亏损
])
def test_cash_rule(cash_, profit, status):
    assert quant.cash(pack(years=years(op_cash=cash_, net_profit=profit))).status == status


@pytest.mark.parametrize("pe_now, hist, status, text", [
    (90.0, range(1, 301), "ok", "市盈率 90.0 倍（2026-11-13），处于自身近 1.2 年的 30% 分位（越低越便宜），估值偏低"),
    (91.0, range(1, 301), "partial", None),
    (210.0, range(1, 301), "fail", None),          # 70% 分位算偏高
    (-5.0, range(1, 301), "fail", "目前亏损，市盈率为负，谈不上安全边际"),
    (20.0, range(1, 101), "unknown", None),         # 不足一年
    (None, (), "unknown", "没有取到市盈率"),
])
def test_price_rule(pe_now, hist, status, text):
    v = quant.price_buffett(pack(pe_now=pe_now, pe_history=tuple(float(x) for x in hist)))
    assert v.status == status
    if text:
        assert v.evidence == text


def test_price_duan_text_and_five_year_span():
    v = quant.price_duan(pack(pe_now=20.0, pe_history=tuple(float(x % 100 + 1) for x in range(1215))))
    assert v.evidence.startswith("按当前利润大约 20 年赚回市值（市盈率 20.0 倍），处于自身近 5 年的 21% 分位")  # ≤20 的有 15×13+5×12=255 个，255/1215
    assert v.status == "ok"


@pytest.mark.parametrize("gms, profits, status", [
    ((40.0, 45.0, 50.0), (1, 1, 1), "ok"),
    ((40.0, 55.0, 50.0), (1, 1, 1), "partial"),
    ((20.0, 45.0, 50.0), (1, 1, 1), "fail"),
    ((40.0, 45.0, 50.0), (1, -1, 1), "fail"),
])
def test_stable_rule(gms, profits, status):
    assert quant.stable(pack(years=years(gross_margin=gms, net_profit=profits))).status == status


def test_stable_names_loss_years():
    assert quant.stable(pack(years=years(net_profit=(1, -1, -2)))).evidence == "2024、2023 年亏损"


@pytest.mark.parametrize("roes, gms, status", [
    ((15, 15, 15), (30, 30, 30), "ok"), ((15, 15, 15), (20, 20, 20), "partial"), ((10, 10, 10), (20, 20, 20), "fail"),
])
def test_quality_rule(roes, gms, status):
    assert quant.quality(pack(years=years(roe=roes, gross_margin=gms))).status == status


def test_folly_rule():
    base = dict(net_profit=(100, 100, 100), op_cash=(90, 90, 90))
    assert quant.folly(pack(years=years(**base, deduct_profit=(95, 95, 95)))).status == "ok"
    v = quant.folly(pack(years=years(**base, deduct_profit=(60, 95, 50))))
    assert v == quant.Verdict("partial", "近 3 年都盈利，但 2025、2023 年扣非净利不到净利润的七成，利润较依赖一次性收益")
    v = quant.folly(pack(years=years(net_profit=(100, 100, 100), op_cash=(10, 10, 10))))
    assert v.status == "partial" and "经营现金流只有净利润的 10%" in v.evidence
    assert quant.folly(pack(years=years(net_profit=(100, -1, 100)))).status == "fail"


# ---------------------------------------------------------------------------
# 模型输出校验
# ---------------------------------------------------------------------------


def good_reply(status="符合", evidence="品牌和定价权明显", summary="多数方面符合"):
    return json.dumps({
        "items": {f"{m.key}.{i.key}": {"status": status, "evidence": evidence} for m, i in qual_items()},
        "summaries": {m.key: summary for m in MASTERS},
    }, ensure_ascii=False)


def test_parse_reply_accepts_wrapped_json_and_ignores_unknown_keys():
    text = "好的，结果如下：\n```json\n" + good_reply()[:-1] + ', "extra": 1, "items2": {}}' + "\n```"
    items, sums = judge.parse_reply(text)
    assert len(items) == 10 and items["buffett.moat"] == ("ok", "品牌和定价权明显") and sums["munger"] == "多数方面符合"
    raw = json.loads(good_reply())
    raw["items"]["evil.key"] = {"status": "符合", "evidence": "x"}
    raw["items"]["duan.culture"] = {"status": "非常符合", "evidence": "<script>alert(1)</script>**粗体**"}
    items, _ = judge.parse_reply(json.dumps(raw, ensure_ascii=False))
    assert "evil.key" not in items
    assert items["duan.culture"] == ("unknown", "scriptalert(1)/script粗体")


@pytest.mark.parametrize("bad", ["建议买入，目标价 2000 元", "我认为护城河很深", "可以逢低加仓", "值得买"])
def test_parse_reply_hides_trading_advice_and_impersonation(bad):
    items, sums = judge.parse_reply(good_reply(evidence=bad, summary=bad))
    assert items["buffett.moat"] == ("unknown", "（模型的说明里含有交易建议式的措辞，已隐藏）")
    assert sums == {}


@pytest.mark.parametrize("text", ["", "没有 JSON", "{坏的 json}", "[1, 2]"])
def test_parse_reply_bad_format(text):
    assert judge.parse_reply(text) == ({}, {})


def test_parse_reply_truncates():
    items, sums = judge.parse_reply(good_reply(evidence="很" * 300, summary="好" * 100))
    assert items["buffett.moat"][1] == "很" * judge.MAX_EVIDENCE + "……"
    assert sums["buffett"] == "好" * judge.MAX_SUMMARY + "……"


@pytest.mark.parametrize("statuses, level", [
    (["ok", "ok", "ok", "partial"], "high"),          # 3.5/4 = 0.875
    (["ok", "partial", "fail", "ok"], "mid"),          # 2.5/4
    (["fail", "fail", "partial", "ok"], "low"),        # 1.5/4
    (["ok", "unknown", "unknown", "unknown"], "unknown"),  # 判断得了的不到一半
    (["ok", "ok", "unknown", "unknown"], "high"),
])
def test_level_of(statuses, level):
    assert judge.level_of(statuses) == level


def test_assemble_fills_missing_model_items_as_unknown():
    p = pack()
    res = judge.assemble(p, quant.evaluate(p), {"buffett.moat": ("ok", "品牌强")}, {"buffett": "好生意"},
                         generated_at="2026-11-15T10:00:00+08:00", source_note="依据")
    b = res.masters[0]
    assert [(i.key, i.status) for i in b.items] == [("roe", "ok"), ("debt", "ok"), ("cash", "ok"), ("moat", "ok"),
                                                    ("circle", "unknown"), ("management", "unknown"), ("price", "ok")]
    assert b.level == "high" and b.summary == "好生意" and res.masters[1].summary == ""
    assert judge.MastersResult.from_json(res.to_json()) == res


def test_messages_contain_rules_materials_and_every_item():
    stored = {"engine": {"fundamentals_report": "毛利率 91%", "final_trade_decision": "**Rating**: Buy 目标价 3000",
                         "investment_debate_state": {"bear_history": "估值偏高"}}}
    msgs = judge.build_messages(pack(), quant.evaluate(pack()), judge.report_excerpt(stored))
    system, human = msgs[0][1], msgs[1][1]
    assert "不要用第一人称" in system and "不给任何交易指令" in system and "信息不足" in system
    for m, i in qual_items():
        assert f"{m.key}.{i.key}" in human
    assert "2025 | 32.5% | 91.2% | 1,720.5 亿" in human and "茅台酒：86.2%" in human
    assert "毛利率 91%" in human and "估值偏高" in human
    assert "Rating" not in human and "目标价 3000" not in human  # 不把评级交给模型


# ---------------------------------------------------------------------------
# 服务
# ---------------------------------------------------------------------------


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


def make(family, *, fetch=None, reply=None):
    calls = {"fetch": 0, "llm": []}
    clock = Clock()

    def _fetch(code):
        calls["fetch"] += 1
        if isinstance(fetch, Exception):
            raise fetch
        return pack(code=code)

    def _llm(messages):
        calls["llm"].append(messages)
        if isinstance(reply, Exception):
            raise reply
        return reply if reply is not None else good_reply()

    ms = MastersService(family.db, _llm, fetch=_fetch, clock=clock, model_name="fake-flash", background=False)
    return ms, calls, clock


def test_service_generates_once_per_day(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    ms, calls, clock = make(family)
    assert ms.saved(mom.id, "600519") is None
    assert ms.start(mom.id, "600519") is True
    result, day = ms.saved(mom.id, "600519")
    assert day == "2026-11-15" and result.masters[0].items[3].evidence == "品牌和定价权明显"
    assert "没有研究报告" in result.source_note and "估值截至 2026-11-13" in result.source_note
    assert ms.start(mom.id, "600519") is False  # 今天已生成：不再花钱
    assert calls["fetch"] == 1 and len(calls["llm"]) == 1
    assert quotas.usage_today(family.db, mom.id, "masters")[0] == 1
    clock.now += timedelta(days=1)
    assert ms.start(mom.id, "600519") is True
    assert ms.saved(mom.id, "600519")[1] == "2026-11-16" and calls["fetch"] == 2


def test_service_isolated_per_user_and_per_report(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    dad = logged_in(family, "dad", "family-admin-2026")
    ms, calls, _ = make(family)
    with family.db.session() as s:
        rid = repo.create_report(s, mom.id, code="600519", trade_date=date(2026, 11, 14)).id
    ms.start(mom.id, "600519")
    assert ms.saved(dad.id, "600519") is None
    assert ms.saved(mom.id, "600519", rid) is None  # 报告入口和今日关注入口分开保存
    with pytest.raises(repo.NotFound):
        ms.start(dad.id, "600519", report_id=rid)   # 别人的报告：找不到
    stored = {"engine": {"fundamentals_report": "报告里的基本面结论"}}
    assert ms.start(mom.id, "600519", report_id=rid, stored=stored) is True
    assert "报告里的基本面结论" in calls["llm"][-1][1][1]
    assert "研究报告 +" in ms.saved(mom.id, "600519", rid)[0].source_note


def test_quota_checked_before_fetch(family, monkeypatch):
    mom = logged_in(family, "mom", "mom-secret-pass")
    monkeypatch.setenv("FAMILY_DAILY_MASTERS_LIMIT", "1")
    ms, calls, _ = make(family)
    ms.start(mom.id, "600519")
    with pytest.raises(quotas.QuotaExceeded, match="大师视角"):
        ms.start(mom.id, "000001")
    assert calls["fetch"] == 1


@pytest.mark.parametrize("fetch, reply, msg", [
    (PackError("x"), None, "数据源暂时取不到这家公司的资料"),
    (None, RuntimeError("api key sk-secret"), "这次没有生成成功"),
])
def test_service_errors_are_friendly_and_not_saved(family, fetch, reply, msg):
    mom = logged_in(family, "mom", "mom-secret-pass")
    ms, _, _ = make(family, fetch=fetch, reply=reply)
    ms.start(mom.id, "600519")
    pending, error = ms.state(mom.id, "600519")
    assert not pending and msg in error and "sk-secret" not in error
    assert ms.saved(mom.id, "600519") is None
    assert quotas.usage_today(family.db, mom.id, "masters")[0] == 1  # 失败也计一次，防反复重试刷费用


def test_garbled_model_reply_still_saves_quant_results(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    ms, _, _ = make(family, reply="抱歉，我无法完成")
    ms.start(mom.id, "600519")
    b = ms.saved(mom.id, "600519")[0].masters[0]
    assert [i.status for i in b.items if i.kind == "quant"] == ["ok", "ok", "ok", "ok"]
    assert {i.status for i in b.items if i.kind == "qual"} == {"unknown"}


def test_corrupted_saved_result_is_ignored(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    with family.db.session() as s:
        repo.save_master_view(s, mom.id, "600519", report_id=None, view_date="2026-11-15", result_json="{bad")
    ms, _, _ = make(family)
    assert ms.saved(mom.id, "600519") is None
    assert ms.start(mom.id, "600519") is True


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------


def test_home_daily_watch_has_masters_entry(family, tmp_path):
    from tests.family_app.test_family_picks import with_picks

    mom = logged_in(family, "mom", "mom-secret-pass")
    with_picks(family, tmp_path).ensure_fresh()
    family.masters, calls, _ = make(family)
    at = run_view("home", mom, family)
    assert not at.exception
    labels = [e.label for e in at.expander]
    assert "🎓 公司600001 · 大师视角（巴菲特 · 段永平 · 芒格）" in labels
    btn = next(b for b in at.button if b.key == "masters_go_w600001")
    btn.click().run()
    assert not at.exception
    t = texts(at)
    assert "🎩 巴菲特视角" in t and "按其公开原则模拟，不代表本人观点" in t and "符合他所关注特征的程度" in t
    assert "近 5 年 ROE：32.5%" in t and "品牌和定价权明显" in t and "原则出处" in t
    assert not any(b.key == "masters_go_w600001" for b in at.button)  # 今天已生成：不再显示按钮


def test_report_page_masters_tab(family):
    mom = logged_in(family, "mom", "mom-secret-pass")
    family.masters, calls, _ = make(family)
    with family.db.session() as s:
        r = repo.create_report(s, mom.id, code="600519", trade_date=date(2026, 11, 14), stock_name="贵州茅台")
        repo.complete_report(s, mom.id, r.id, state={"engine": {"fundamentals_report": "现金流强"}, "meta": {}},
                             rating="Hold")
        rid = r.id
    at = AppTest.from_string(
        f"from family_app.ui.views import report_view\nreport_view.render_report({mom.id}, {rid})\n", default_timeout=60)
    at.session_state[svc.SESSION_USER] = mom
    at.run()
    assert not at.exception and "大师视角" in [t.label for t in at.tabs]
    next(b for b in at.button if b.key == f"masters_go_r{rid}").click().run()
    assert not at.exception and "🧭 段永平视角" in texts(at) and "现金流强" in calls["llm"][-1][1][1]


def test_masters_entry_hidden_without_service(family, tmp_path):
    from tests.family_app.test_family_picks import with_picks

    mom = logged_in(family, "mom", "mom-secret-pass")
    with_picks(family, tmp_path).ensure_fresh()
    at = run_view("home", mom, family)
    assert not at.exception and not any("大师视角" in e.label for e in at.expander)


def test_masters_html_escapes_model_text(family):
    from family_app.ui.views.masters_view import _master_html

    p = pack()
    res = judge.assemble(p, quant.evaluate(p), {"buffett.moat": ("ok", "<img src=x onerror=alert(1)>")}, {},
                         generated_at="2026-11-15T10:00:00+08:00", source_note="")
    html = _master_html(res.masters[0])
    assert "<img" not in html and "&lt;img" in html


def test_roe_text_states_how_many_years():
    # 中远海控实测：周期高点拉高平均值，只有 3 年达标
    v = quant.roe(pack(years=years(roe=(13.2, 22.6, 11.8, 59.8, 100.6))))
    assert v == quant.Verdict("partial", "近 5 年 ROE：13.2%、22.6%、11.8%、59.8%、100.6%（2025→2021 年报），"
                                         "5 年里有 3 年达到 15%（平均达标）")
    assert quant.roe(pack(years=years(roe=(20.0, 20.0, 14.9)))).evidence.endswith("3 年里有 2 年达到 15%")
    assert quant.roe(pack(years=years(roe=(3.4, 2.5, 3.5)))).evidence.endswith("3 年里有 0 年达到 15%")


def test_price_unknown_reason_distinguishes_losses_from_new_listing():
    # 宏桥控股实测：上市多年，但近 5 年多数时间亏损，正的市盈率不足一年
    v = quant.price_buffett(pack(pe_now=6.4, pe_history=tuple(float(x) for x in range(1, 101)), pe_days=1211))
    assert v == quant.Verdict("unknown", "市盈率 6.4 倍；近 5 年多数时间亏损（市盈率为负），没法和自身历史比较")
    v = quant.price_buffett(pack(pe_now=6.4, pe_history=tuple(float(x) for x in range(1, 101)), pe_days=100))
    assert "上市不足一年或估值记录不足" in v.evidence
