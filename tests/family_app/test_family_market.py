"""family_app.market：交易时段、腾讯报价解析与状态、新浪兜底、行业分类。全部离线。"""

from datetime import date, datetime
from decimal import Decimal

import pytest

from family_app.market import industry as ind
from family_app.market import session as sess
from family_app.market.quotes import (
    SOURCE_SINA,
    SOURCE_TENCENT,
    QuoteService,
    QuoteStatus,
    RawTencentQuote,
    classify_daily_bar,
    classify_tencent,
    parse_tencent_response,
)

BJ = sess.BEIJING


def bj(y, m, d, hh=0, mm=0, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=BJ)


# 2026-11-12 是周四，11-13 周五，11-14 周六，11-16 周一
THU, FRI, SAT, MON = (2026, 11, 12), (2026, 11, 13), (2026, 11, 14), (2026, 11, 16)


def tencent_line(prefix_code, name, price, prev, open_, volume, qtime, change="0.41"):
    """按实测格式造一行：88 个字段，关键字段放在实测位置。"""
    v = [""] * 88
    v[0], v[1], v[2] = "1", name, prefix_code[2:]
    v[3], v[4], v[5], v[6] = price, prev, open_, volume
    v[30], v[32] = qtime, change
    return f'v_{prefix_code}="{"~".join(v)}";\n'


# ---------------------------------------------------------------------------
# 交易时段
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "now,expected",
    [
        (bj(*THU, 9, 29, 59), False),
        (bj(*THU, 9, 30), True),
        (bj(*THU, 11, 29, 59), True),
        (bj(*THU, 11, 30), False),
        (bj(*THU, 12, 59, 59), False),
        (bj(*THU, 13, 0), True),
        (bj(*THU, 14, 59, 59), True),
        (bj(*THU, 15, 0), False),
        (bj(*SAT, 10, 0), False),
    ],
)
def test_in_continuous_session(now, expected):
    assert sess.in_continuous_session(now) is expected


@pytest.mark.parametrize(
    "now,expected",
    [
        (bj(*THU, 16, 0), bj(*THU, 15, 0)),
        (bj(*THU, 12, 0), bj(*THU, 11, 30)),
        (bj(*THU, 14, 0), bj(*THU, 11, 30)),   # 盘中：上一个结束点
        (bj(*THU, 9, 0), bj(2026, 11, 11, 15, 0)),
        (bj(*SAT, 10, 0), bj(*FRI, 15, 0)),
        (bj(*MON, 8, 0), bj(*FRI, 15, 0)),     # 周一盘前 → 上周五收盘
    ],
)
def test_last_session_end(now, expected):
    assert sess.last_session_end(now) == expected


def test_session_converts_other_timezones():
    # 芝加哥 2026-11-11 21:00（CST, UTC-6）= 北京 11-12 11:00，交易中
    from datetime import timedelta, timezone

    chicago = datetime(2026, 11, 11, 21, 0, tzinfo=timezone(timedelta(hours=-6)))
    assert sess.in_continuous_session(chicago)
    assert sess.describe_market_phase(chicago) == "上午交易中"


def test_naive_datetime_rejected():
    with pytest.raises(ValueError):
        sess.in_continuous_session(datetime(2026, 11, 12, 10, 0))


@pytest.mark.parametrize(
    "now,expected",
    [(bj(*THU, 15, 0), date(*THU)), (bj(*THU, 14, 0), date(2026, 11, 11)), (bj(*MON, 10), date(*FRI))],
)
def test_last_completed_trading_day(now, expected):
    assert sess.last_completed_trading_day(now) == expected


# ---------------------------------------------------------------------------
# 腾讯解析
# ---------------------------------------------------------------------------


def test_parse_real_shape():
    text = tencent_line("sh600519", "贵州茅台", "1408.00", "1402.30", "1395.13", "22597", "20261112132316")
    r = parse_tencent_response(text)["sh600519"]
    assert r == RawTencentQuote(
        code="600519",
        name="贵州茅台",
        price=Decimal("1408.00"),
        prev_close=Decimal("1402.30"),
        open=Decimal("1395.13"),
        volume_lots=22597,
        change_pct=Decimal("0.41"),
        quote_time=bj(*THU, 13, 23, 16),
    )


def test_parse_keeps_market_prefix_distinct():
    # sz000001 平安银行 与 sh000001 上证指数 代码相同，必须按前缀区分
    text = tencent_line("sz000001", "平安银行", "11.77", "11.71", "11.69", "1", "20261112132316") + tencent_line(
        "sh000001", "上证指数", "3400.00", "3390.00", "3391.00", "1", "20261112132316"
    )
    r = parse_tencent_response(text)
    assert r["sz000001"].name == "平安银行" and r["sh000001"].name == "上证指数"


def test_parse_ignores_garbage_and_short_lines():
    assert parse_tencent_response('v_pv_none_match="1";\nnonsense;\nv_sh600519="1~x~600519";') == {}
    assert parse_tencent_response("") == {}


def test_parse_bad_numbers_become_none():
    text = tencent_line("sh600519", "贵州茅台", "", "abc", "nan", "-", "bad-time")
    r = parse_tencent_response(text)["sh600519"]
    assert (r.price, r.prev_close, r.open, r.volume_lots, r.quote_time) == (None, None, None, None, None)


# ---------------------------------------------------------------------------
# 报价状态
# ---------------------------------------------------------------------------


def raw(price="1408.00", prev="1402.30", open_="1395.13", vol=22597, qt=None):
    return RawTencentQuote(
        "600519", "贵州茅台",
        Decimal(price) if price else None,
        Decimal(prev) if prev else None,
        Decimal(open_) if open_ else None,
        vol, Decimal("0.41"), qt,
    )


def test_live_during_session():
    status, price, note = classify_tencent(raw(qt=bj(*THU, 10, 0, 0)), bj(*THU, 10, 4, 59))
    assert status is QuoteStatus.LIVE and price == Decimal("1408.00")
    assert "2026-11-12 10:00:00" in note


def test_stale_during_session_when_not_updating():
    status, _, note = classify_tencent(raw(qt=bj(*THU, 10, 0)), bj(*THU, 10, 6))
    assert status is QuoteStatus.STALE and "6 分钟" in note


def test_weekday_holiday_is_stale_not_live():
    # 节假日（无日历）：盘中时段但行情停在上个交易日 → 可能已过期，绝不说成实时
    status, _, note = classify_tencent(raw(qt=bj(2026, 11, 11, 15, 0, 3)), bj(*THU, 10, 0))
    assert status is QuoteStatus.STALE


def test_after_close_is_closed():
    status, _, note = classify_tencent(raw(qt=bj(*THU, 15, 0, 3)), bj(*THU, 20, 0))
    assert status is QuoteStatus.CLOSED and "收盘价" in note


def test_lunch_break_is_closed_with_morning_note():
    status, _, note = classify_tencent(raw(qt=bj(*THU, 11, 29, 58)), bj(*THU, 12, 10))
    assert status is QuoteStatus.CLOSED and "午间休市" in note


def test_weekend_shows_friday_close():
    status, _, _ = classify_tencent(raw(qt=bj(*FRI, 15, 0, 2)), bj(*SAT, 11, 0))
    assert status is QuoteStatus.CLOSED


def test_monday_premarket_with_friday_close():
    status, _, _ = classify_tencent(raw(qt=bj(*FRI, 15, 0, 2)), bj(*MON, 9, 0))
    assert status is QuoteStatus.CLOSED


def test_after_close_but_old_quote_is_stale():
    status, _, note = classify_tencent(raw(qt=bj(2026, 11, 10, 15, 0)), bj(*THU, 20, 0))
    assert status is QuoteStatus.STALE and "节假日" in note


def test_suspended_no_volume_after_open():
    status, price, note = classify_tencent(raw(open_="0.00", vol=0, qt=bj(*THU, 10, 30)), bj(*THU, 10, 31))
    assert status is QuoteStatus.SUSPENDED and price == Decimal("1408.00") and "停牌" in note


def test_zero_volume_before_open_is_not_suspended():
    status, _, _ = classify_tencent(raw(open_="0.00", vol=0, qt=bj(2026, 11, 11, 15, 0, 3)), bj(*THU, 9, 0))
    assert status is QuoteStatus.CLOSED


def test_zero_price_uses_prev_close_as_suspended():
    status, price, _ = classify_tencent(raw(price="0.00", qt=bj(*THU, 10, 0)), bj(*THU, 10, 1))
    assert status is QuoteStatus.SUSPENDED and price == Decimal("1402.30")


def test_no_price_at_all_is_unavailable():
    status, price, _ = classify_tencent(raw(price="", prev="", qt=bj(*THU, 10, 0)), bj(*THU, 10, 1))
    assert status is QuoteStatus.UNAVAILABLE and price is None


def test_missing_timestamp_is_stale():
    status, _, note = classify_tencent(raw(qt=None), bj(*THU, 10, 0))
    assert status is QuoteStatus.STALE and "时间戳" in note


def test_future_timestamp_is_stale():
    status, _, _ = classify_tencent(raw(qt=bj(*THU, 10, 10)), bj(*THU, 10, 0))
    assert status is QuoteStatus.STALE


@pytest.mark.parametrize(
    "bar,now,status",
    [
        (date(*THU), bj(*THU, 20), QuoteStatus.CLOSED),
        (date(2026, 11, 11), bj(*THU, 10), QuoteStatus.CLOSED),   # 盘中：昨收是最近完成的交易日
        (date(*THU), bj(*THU, 10), QuoteStatus.STALE),            # 当天未收盘的日K
        (date(2026, 11, 10), bj(*THU, 20), QuoteStatus.STALE),
    ],
)
def test_daily_bar_never_live(bar, now, status):
    assert classify_daily_bar(bar, now)[0] is status


# ---------------------------------------------------------------------------
# QuoteService
# ---------------------------------------------------------------------------


class Mono:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def mono():
    return Mono()


def make_service(tencent_text="", tencent_exc=None, sina=None, now=None, mono=None):
    calls = {"tencent": [], "sina": []}

    def fetch_tencent(codes):
        calls["tencent"].append(list(codes))
        if tencent_exc:
            raise tencent_exc
        return tencent_text

    def fetch_sina(code):
        calls["sina"].append(code)
        v = (sina or {}).get(code)
        if isinstance(v, Exception):
            raise v
        return v

    svc = QuoteService(
        fetch_tencent=fetch_tencent,
        fetch_daily_close=fetch_sina,
        clock=lambda: now or bj(*THU, 10, 1),
        monotonic=mono or Mono(),
    )
    return svc, calls


def test_service_batch_and_every_code_present():
    text = tencent_line("sh600519", "贵州茅台", "1408.00", "1402.30", "1395.13", "22597", "20261112100000")
    svc, calls = make_service(text, sina={"000001": (date(2026, 11, 11), Decimal("11.71"))})
    out = svc.get_quotes(["600519", "sz000001", "600519"])
    assert set(out) == {"600519", "000001"}
    assert calls["tencent"] == [["600519", "000001"]]  # 去重、一次批量

    q = out["600519"]
    assert (q.status, q.source, q.price, q.is_realtime, q.status_label) == (
        QuoteStatus.LIVE, SOURCE_TENCENT, Decimal("1408.00"), True, "实时"
    )
    fb = out["000001"]  # 腾讯没返回 → 新浪兜底
    assert (fb.source, fb.price, fb.is_realtime) == (SOURCE_SINA, Decimal("11.71"), False)
    assert fb.quote_time == bj(2026, 11, 11, 15, 0)


def test_service_tencent_down_falls_back_to_sina():
    svc, _ = make_service(tencent_exc=ConnectionError(), sina={"600519": (date(2026, 11, 11), Decimal("1402.3"))})
    q = svc.get_quote("600519")
    assert q.source == SOURCE_SINA and not q.is_realtime and "暂时无法获取" in q.note


def test_service_everything_down_is_unavailable_not_zero():
    svc, _ = make_service(tencent_exc=ConnectionError(), sina={"600519": TimeoutError()})
    q = svc.get_quote("600519")
    assert q.status is QuoteStatus.UNAVAILABLE and q.price is None and not q.has_price


def test_service_invalid_code_reported_not_raised():
    svc, calls = make_service()
    out = svc.get_quotes(["00700"])
    assert out["00700"].status is QuoteStatus.UNAVAILABLE and "港股" in out["00700"].note
    assert calls["tencent"] == []


def test_service_cache_ttl(mono):
    text = tencent_line("sh600519", "贵州茅台", "1408.00", "1402.30", "1395.13", "22597", "20261112100000")
    svc, calls = make_service(text, mono=mono)
    svc.get_quote("600519")
    mono.t = 29
    svc.get_quote("600519")
    assert len(calls["tencent"]) == 1
    mono.t = 31
    svc.get_quote("600519")
    assert len(calls["tencent"]) == 2


def test_service_does_not_cache_unavailable(mono):
    svc, calls = make_service(tencent_exc=ConnectionError(), mono=mono)
    svc.get_quote("600519")
    svc.get_quote("600519")
    assert len(calls["tencent"]) == 2


def test_service_batches_large_portfolios():
    svc, calls = make_service(tencent_exc=ConnectionError())
    codes = [f"600{i:03d}" for i in range(120)]
    svc.get_quotes(codes)
    assert [len(c) for c in calls["tencent"]] == [50, 50, 20]


def test_service_logs_do_not_contain_codes(caplog):
    svc, _ = make_service(tencent_exc=ConnectionError("boom 600519"), sina={"600519": TimeoutError()})
    with caplog.at_level("WARNING"):
        svc.get_quote("600519")
    assert caplog.records and "600519" not in caplog.text


# ---------------------------------------------------------------------------
# 行业
# ---------------------------------------------------------------------------


def test_parse_em2016():
    assert ind.parse_em2016("食品饮料-饮料-白酒") == ("食品饮料", "饮料", "白酒")
    assert ind.parse_em2016("银行") == ("银行", "", "")
    assert ind.parse_em2016("") is None and ind.parse_em2016(None) is None


def test_parse_em_response_shapes():
    ok = {"success": True, "code": 0, "result": {"data": [
        {"SECURITY_CODE": "600519", "EM2016": "食品饮料-饮料-白酒"},
        {"SECURITY_CODE": "000001", "EM2016": None},
    ]}}
    assert ind.parse_em_response(ok) == {"600519": "食品饮料-饮料-白酒"}
    assert ind.parse_em_response({"success": False, "code": 9201, "message": "返回数据为空"}) == {}
    with pytest.raises(ind.IndustryFetchError):
        ind.parse_em_response({"success": False, "code": 500, "message": "err"})


def make_industry(responses, mono):
    calls = []

    def fetch(codes):
        calls.append(list(codes))
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    return ind.IndustryService(fetch=fetch, clock=lambda: bj(*THU, 10), monotonic=mono), calls


def test_industry_service_caches_and_reports_unknown(mono):
    svc, calls = make_industry([{"600519": "食品饮料-饮料-白酒"}], mono)
    out = svc.get_industries(["600519", "000001"])
    assert out["600519"].level1 == "食品饮料" and out["600519"].source == "东方财富行业分类"
    assert out["000001"] is None
    again = svc.get_industries(["600519", "000001"])
    assert again["600519"].label == "食品饮料-饮料-白酒" and len(calls) == 1


def test_industry_failure_backs_off_then_retries(mono):
    svc, calls = make_industry([ConnectionError(), {"600519": "食品饮料-饮料-白酒"}], mono)
    assert svc.get_industries(["600519"])["600519"] is None
    mono.t = 60
    assert svc.get_industries(["600519"])["600519"] is None
    assert len(calls) == 1  # 5 分钟内不重试
    mono.t = 301
    assert svc.get_industries(["600519"])["600519"].level1 == "食品饮料"


def test_industry_cache_expires_after_a_day(mono):
    svc, calls = make_industry([{"600519": "食品饮料-饮料-白酒"}, {"600519": "食品饮料-饮料-白酒"}], mono)
    svc.get_industries(["600519"])
    mono.t = ind.CACHE_TTL_SECONDS + 1
    svc.get_industries(["600519"])
    assert len(calls) == 2
