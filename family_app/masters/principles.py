"""三位投资人的原则清单（2026-11-15 与用户确认）。

``kind="quant"`` 的条目由 ``quant.py`` 按固定口径计算——阈值是我们定的量化口径，不是他们本人给的数字；
``kind="qual"`` 的条目由模型对照材料判断，``question`` 就是交给模型的检查要求。
改条目的 key 会让旧的保存结果对不上标签（显示时按保存的 label，不受影响，但测试会提醒）。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    key: str
    label: str
    kind: str          # "quant" 程序计算 / "qual" 模型判断
    question: str      # 检查什么（显示给家人，也交给模型）
    basis: str         # 出处（显示给家人）


@dataclass(frozen=True)
class Master:
    key: str
    name: str
    emoji: str
    sources: str
    items: tuple[Item, ...]

    def item(self, key: str) -> Item:
        return next(i for i in self.items if i.key == key)


BUFFETT = Master(
    key="buffett",
    name="巴菲特",
    emoji="🎩",
    sources="伯克希尔·哈撒韦历年致股东信",
    items=(
        Item("roe", "长期盈利能力", "quant", "近 5 年 ROE 是否都在 15% 以上",
             "1979 年致股东信：衡量经营好坏，首要看不靠过度举债取得的净资产收益率"),
        Item("debt", "负债保守", "quant", "资产负债率是否在 50% 以下（银行、保险等金融企业不适用）",
             "多次表示不愿靠大量借债换取回报"),
        Item("cash", "赚的是真钱", "quant", "近 5 年经营现金流合计是否达到净利润合计的 80%",
             "重视「所有者收益」，而不是账面利润"),
        Item("moat", "护城河", "qual",
             "公司是否有持久的竞争优势：品牌、成本、网络效应、牌照或转换成本；优势能否维持十年以上",
             "反复强调「持久的竞争优势」"),
        Item("circle", "能力圈", "qual",
             "生意是否简单易懂、普通人能否说清它靠什么赚钱；十年后这门生意大概率还在吗",
             "1996 年致股东信：能力圈的大小不重要，知道边界在哪最重要"),
        Item("management", "管理层", "qual",
             "管理层是否坦诚、为股东着想；资本配置（分红、回购、并购、扩张）是否理性",
             "对管理层「诚信与能力」的一贯要求"),
        Item("price", "价格与安全边际", "quant", "当前市盈率在自身近 5 年中处于什么位置",
             "安全边际（继承自格雷厄姆）"),
    ),
)

DUAN = Master(
    key="duan",
    name="段永平",
    emoji="🧭",
    sources="雪球问答与公开访谈",
    items=(
        Item("business", "好生意", "qual",
             "商业模式能否长期赚钱：产品是否有差异化和定价权，是否不需要持续投入大量资金就能维持",
             "「好生意、好公司、好价格」，好生意排第一"),
        Item("culture", "好公司（本分）", "qual",
             "企业文化是否「本分」：是否专注主业、诚信对待用户和股东，有没有急功近利、夸大宣传的迹象",
             "他最常提的「本分」：做对的事情，把事情做对"),
        Item("stable", "盈利稳定", "quant", "近 5 年有没有亏损年份，毛利率波动是否不大",
             "看得懂的生意，利润应当可预期"),
        Item("understand", "看得懂吗", "qual",
             "能否用几句话说清这家公司靠什么赚钱，以及未来十年大致会怎样；看不清就应当判为不符合",
             "「不懂不做」"),
        Item("price", "好价格", "quant", "按当前利润大约多少年赚回市值（市盈率），与自身近 5 年相比贵不贵",
             "「买股票就是买公司」，用未来现金流折现来想"),
        Item("stop_doing", "不为清单", "qual",
             "是否存在他明确回避的情况：频繁融资或高负债扩张、主业不清、多元化乱投资、财务或信披有疑点",
             "他的「不为清单」"),
    ),
)

MUNGER = Master(
    key="munger",
    name="芒格",
    emoji="🔄",
    sources="公开演讲（1986 年哈佛西湖学校演讲、1995 年《人类误判心理学》等）",
    items=(
        Item("invert", "反过来想", "qual",
             "列出这家公司最可能失败的 2～3 种方式。符合 = 没看到明显会导致失败的风险；"
             "部分符合 = 有需要警惕的风险；不符合 = 存在可能致命的风险",
             "「反过来想，总是反过来想」"),
        Item("quality", "质量优先", "quant", "近 5 年平均 ROE 是否 ≥15%、平均毛利率是否 ≥30%",
             "宁可用合理的价格买伟大的公司，也不用便宜的价格买平庸的公司"),
        Item("incentive", "激励机制", "qual",
             "管理层和大股东的利益是否与小股东一致：近期增持还是减持、股权激励是否合理、有没有损害小股东的迹象",
             "「给我看激励机制，我就告诉你结果」"),
        Item("too_hard", "太难的不碰", "qual",
             "行业是否变化太快、技术路线或政策太难预测，以至于很难判断十年后的样子",
             "他的「太难」篮子"),
        Item("folly", "避免愚蠢", "quant", "近 5 年有没有亏损、利润是否依赖一次性收益、现金流是否严重跟不上利润",
             "避免愚蠢比追求聪明更重要"),
    ),
)

MASTERS: tuple[Master, ...] = (BUFFETT, DUAN, MUNGER)
BY_KEY = {m.key: m for m in MASTERS}

STATUS_ICON = {"ok": "✅", "partial": "⚠️", "fail": "❌", "unknown": "❓"}
STATUS_TEXT = {"ok": "符合", "partial": "部分符合", "fail": "不符合", "unknown": "信息不足"}
LEVEL_TEXT = {"high": "较高", "mid": "一般", "low": "较低", "unknown": "信息不足，难以判断"}
DISCLAIMER = "按其公开原则模拟，不代表本人观点"


def qual_items() -> list[tuple[Master, Item]]:
    return [(m, i) for m in MASTERS for i in m.items if i.kind == "qual"]
