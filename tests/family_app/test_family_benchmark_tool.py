"""scripts/family_benchmark.py 的费用计算与数字提取（离线）。"""

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "family_benchmark", Path(__file__).resolve().parents[2] / "scripts" / "family_benchmark.py"
)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


def test_deepseek_peak_hours():
    assert bench.deepseek_is_peak(datetime(2026, 11, 12, 2, 0, tzinfo=timezone.utc))      # 周四 02:00 UTC
    assert not bench.deepseek_is_peak(datetime(2026, 11, 12, 5, 0, tzinfo=timezone.utc))
    assert not bench.deepseek_is_peak(datetime(2026, 11, 14, 2, 0, tzinfo=timezone.utc))  # 周六


def test_deepseek_cost_hand_calculated():
    usage = {"deepseek-flash": {"input": 1_000_000, "output": 100_000, "cache_hit": 400_000},
             "deepseek-v4-pro": {"input": 50_000, "output": 10_000, "cache_hit": 0}}
    off = bench.estimate_cost("deepseek", usage, datetime(2026, 11, 12, 12, tzinfo=timezone.utc))
    # flash: 600k×0.15 + 400k×0.003 + 100k×0.60 = 0.09 + 0.0012 + 0.06 = 0.1512
    # pro:   50k×0.66 + 10k×1.98 = 0.033 + 0.0198 = 0.0528
    assert off["currency"] == "USD" and off["total"] == pytest.approx(0.204, abs=1e-6)
    peak = bench.estimate_cost("deepseek", usage, datetime(2026, 11, 12, 2, tzinfo=timezone.utc))
    assert peak["total"] == pytest.approx(0.408, abs=1e-6) and peak["notes"] == ["高峰价"]


def test_qwen_cost_and_unknown_model():
    out = bench.estimate_cost("qwen", {"qwen-flash": {"input": 1_000_000, "output": 100_000},
                                        "qwen-xyz": {"input": 1, "output": 1}}, datetime.now(timezone.utc))
    assert out["currency"] == "CNY" and out["total"] == pytest.approx(0.30)   # 0.15 + 0.15
    assert any(l["cost"] is None for l in out["by_model"])


@pytest.mark.parametrize(
    "pattern,text,value",
    [
        (r"PE\s*[（(]?\s*TTM\s*[）)]?[^0-9\-]{0,15}([0-9]+(?:\.[0-9]+)?)", "PE（TTM）：21.38x", 21.38),
        (r"PE\s*[（(]?\s*TTM\s*[）)]?[^0-9\-]{0,15}([0-9]+(?:\.[0-9]+)?)", "PE (TTM): 21.42", 21.42),
        (r"总市值[^0-9]{0,15}([0-9][0-9,]*(?:\.[0-9]+)?)\s*亿", "总市值：17566.02 亿元", 17566.02),
        (r"总市值[^0-9]{0,15}([0-9][0-9,]*(?:\.[0-9]+)?)\s*亿", "总市值 17,566.02亿", 17566.02),
        (r"收盘价[^0-9]{0,15}([0-9]+(?:\.[0-9]+)?)", "最新收盘价：1402.30", 1402.30),
    ],
)
def test_number_extraction(pattern, text, value):
    assert bench._first_number(pattern, text) == value


def test_number_extraction_missing():
    assert bench._first_number(r"总市值[^0-9]{0,15}([0-9]+)\s*亿", "没有这个字段") is None


@pytest.mark.parametrize(
    "text,value",
    [
        ("最新收盘价（2026-11-11）：1402.30", 1402.30),
        ("最新收盘价：1402.30（2026-11-11）", 1402.30),
        ("收盘价 2026年11月11日 为 1402.3 元", 1402.3),
        ("收盘价（11-11）：1402.30", 1402.30),
        ("最新收盘价：1402.30", 1402.30),
    ],
)
def test_price_after_skips_dates(text, value):
    """首次实测时把「收盘价（2026-11-11）」里的 2026 当成了价格。"""
    assert bench.price_after("收盘价", text) == value


def test_price_after_missing():
    assert bench.price_after("收盘价", "报告没有提到") is None
