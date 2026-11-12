"""family_app.research.terms：引擎英文标题与评级词的中文显示。"""

import pytest

from family_app.research.terms import localize, rating_cn


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("**Rating**: Underweight", "**研究评级**：偏谨慎"),
        ("**Executive Summary**: 对600519维持Hold。", "**核心结论**：对600519维持中性。"),
        ("**Investment Thesis**: x", "**研究逻辑**：x"),
        ("**Time Horizon**: 3-6个月", "**研究周期**：3-6个月"),
        ("**Recommendation**: Hold", "**研究意见**：中性"),
        ("**Rationale**: x", "**理由**：x"),
        ("**Strategic Actions**: x", "**策略思路**：x"),
        ("**Action**: Hold", "**交易员倾向**：中性"),
        ("**Reasoning**: x", "**理由**：x"),
        ("FINAL TRANSACTION PROPOSAL: **HOLD**", "交易员结论：**中性**"),
        ("Recommendation: Hold", "研究意见：中性"),
        ("- Rationale： 理由", "- 理由：理由"),
        ("最终决策应为Underweight，而不是Buy或继续机械性Hold", "最终决策应为偏谨慎，而不是积极或继续机械性中性"),
        ("评级（Buy / Overweight / Hold / Underweight / Sell）", "评级（积极 / 偏积极 / 中性 / 偏谨慎 / 谨慎）"),
        ("Buy（基于风险收益比）", "积极（基于风险收益比）"),
        ("**SELL**", "**谨慎**"),
    ],
)
def test_localize(raw, expected):
    assert localize(raw) == expected


@pytest.mark.parametrize(
    "text",
    # 与 rating.py 的边界矩阵同一类陷阱：不能把更长的词或普通英文误换
    ["Sell-off 抛售潮", "Buyer interest", "HOLDING period", "buy-side", "hold the line", "Holdings", "Selling pressure",
     "Overweighted", "Buy_back", "Hold2"],
)
def test_localize_leaves_longer_words_alone(text):
    assert localize(text) == text


def test_localize_is_noop_on_chinese_and_empty():
    assert localize("") == "" and localize(None) is None
    assert localize("纯中文内容，没有英文。") == "纯中文内容，没有英文。"


def test_rating_cn():
    assert [rating_cn(r) for r in ("Buy", "Overweight", "Hold", "Underweight", "Sell")] == ["积极", "偏积极", "中性", "偏谨慎", "谨慎"]
    assert rating_cn(None) == "无" and rating_cn("Weird") == "Weird"
