"""把引擎输出里的英文标题和评级词换成中文——只在显示时换，数据库里保存原文。

为什么不改引擎：原项目的评级解析（agents/utils/rating.py）、决策记忆与绩效统计都依赖
``**Rating**: Hold`` 这种英文格式，CLAUDE.md 明确警告改错会静默改写评级。家庭版原样保存
引擎输出（见 research/runner.py），显示、导出时再经过这里。

评级的中文说法刻意不用「买入 / 卖出」，避免读起来像交易指令。
"""

from __future__ import annotations

import re

RATING_CN: dict[str, str] = {
    "Buy": "积极",
    "Overweight": "偏积极",
    "Hold": "中性",
    "Underweight": "偏谨慎",
    "Sell": "谨慎",
}

# 引擎结构化输出的英文小标题（tradingagents/agents/schemas.py 的 render_* 函数）
HEADINGS_CN: dict[str, str] = {
    "Rating": "研究评级",
    "Executive Summary": "核心结论",
    "Investment Thesis": "研究逻辑",
    "Time Horizon": "研究周期",
    "Recommendation": "研究意见",
    "Rationale": "理由",
    "Strategic Actions": "策略思路",
    "Action": "交易员倾向",
    "Reasoning": "理由",
}

_HEADING_ALT = "|".join(sorted((re.escape(h) for h in HEADINGS_CN), key=len, reverse=True))
# **Rating**: / **Rating**： / 行首的 Rating:
_BOLD_HEADING = re.compile(rf"\*\*({_HEADING_ALT})\*\*\s*[:：][ \t]*")
_PLAIN_HEADING = re.compile(rf"(?m)^(\s*(?:[-*]\s+)?)({_HEADING_ALT})\s*[:：][ \t]*")
_FINAL_PROPOSAL = re.compile(r"FINAL TRANSACTION PROPOSAL\s*[:：][ \t]*")

# 评级词的边界沿用 rating.py 的规则：后面不能延续成更长的词（字母、数字、下划线、连字符），
# 否则「Sell-off」「Buyer」会被误换。只认首字母大写和全大写两种写法。
_RATING_FORMS = {form: cn for word, cn in RATING_CN.items() for form in (word, word.upper())}
_RATING_ALT = "|".join(sorted(_RATING_FORMS, key=len, reverse=True))
_RATING_WORD = re.compile(rf"(?<![A-Za-z0-9_\-])({_RATING_ALT})(?![A-Za-z0-9_\-])")


def rating_cn(rating: str | None) -> str:
    if not rating:
        return "无"
    return RATING_CN.get(rating, rating)


def localize(text: str) -> str:
    """英文标题 → 中文，评级词 → 中文。其它内容一字不动。"""
    if not text:
        return text
    text = _BOLD_HEADING.sub(lambda m: f"**{HEADINGS_CN[m.group(1)]}**：", text)
    text = _PLAIN_HEADING.sub(lambda m: f"{m.group(1)}{HEADINGS_CN[m.group(2)]}：", text)
    text = _FINAL_PROPOSAL.sub("交易员结论：", text)
    return _RATING_WORD.sub(lambda m: _RATING_FORMS[m.group(1)], text)
