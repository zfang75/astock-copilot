"""定性条目（📝）交给模型判断，再和量化条目合成最终结果。

模型的输出一律当作不可信输入：
- 只认 JSON 里我们给出的条目 key，状态只认四个中文词，其余一律按「信息不足」；
- 依据和一句话总结限长，出现买卖指令、目标价、第一人称冒充（「我认为」）的整句隐藏；
- 每位的「符合程度」由程序按条目结果计算，不让模型给。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass

from family_app.masters import quant
from family_app.masters.data import Pack
from family_app.masters.principles import LEVEL_TEXT, MASTERS, qual_items

MAX_EVIDENCE = 160
MAX_SUMMARY = 80
MAX_REPORT_SECTION = 5000
MAX_REPORT_CHARS = 20000

STATUS_FROM_TEXT = {"符合": "ok", "部分符合": "partial", "不符合": "fail", "信息不足": "unknown"}
SCORES = {"ok": 1.0, "partial": 0.5, "fail": 0.0}

# 交易指令 / 目标价 / 冒充本人。出现就隐藏整句（宁可少说，也不能让页面像在给建议）
_BANNED = re.compile(
    r"买入|卖出|加仓|减仓|建仓|清仓|止损|抄底|补仓|目标价|值得买|可以买|建议(?:买|持有|关注|配置)"
    r"|(?:我|本人)(?:认为|觉得|会|不会|喜欢|买|卖|看好|看空)"
)

# 研究报告里交给模型的章节：不给最终决策和评级，免得模型照着评级写成买卖意见
REPORT_SECTIONS = (
    ("fundamentals_report", "基本面分析"),
    ("news_report", "新闻舆情"),
    ("policy_report", "政策分析"),
    ("lockup_report", "解禁与减持"),
    ("investment_debate_state.bull_history", "看多观点"),
    ("investment_debate_state.bear_history", "看空观点"),
)

SYSTEM_PROMPT = """你是专业投研平台里的「投资原则对照」助手。任务是把一家 A 股公司的材料，逐条对照几位投资人公开阐述过的原则，判断「是否符合」。读者是有经验的个人投资者。

必须遵守：
1. 只能依据下面给出的材料判断。材料里没有、或不足以判断的，状态写「信息不足」，依据写明缺什么。不要用你自己记得的公司信息补充，不要编造任何数字、事件或人名。
2. 你不是这几位投资人本人，不要用第一人称，不要写「巴菲特认为」「段永平会说」之类的话，也不要引用或编造他们的语录。只写「按这条原则，……」式的客观判断。
3. 不给任何交易指令：不写买入、卖出、加仓、减仓、止损、目标价，也不写「值得买」「建议关注」。
4. 依据要具体，尽量引用材料里的事实或数字，每条不超过 80 个字。
5. 状态只能是这四个词之一：符合、部分符合、不符合、信息不足。
6. 只输出一个 JSON 对象，不要输出任何其它文字或代码块标记。"""


@dataclass(frozen=True)
class ItemResult:
    key: str
    label: str
    kind: str
    status: str
    evidence: str


@dataclass(frozen=True)
class MasterResult:
    key: str
    name: str
    emoji: str
    level: str
    summary: str
    items: tuple[ItemResult, ...]

    @property
    def level_text(self) -> str:
        return LEVEL_TEXT[self.level]


@dataclass(frozen=True)
class MastersResult:
    code: str
    name: str
    generated_at: str
    source_note: str
    missing: tuple[str, ...]
    masters: tuple[MasterResult, ...]

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "MastersResult":
        d = json.loads(text)
        masters = tuple(
            MasterResult(**{**m, "items": tuple(ItemResult(**i) for i in m["items"])}) for m in d["masters"]
        )
        return cls(code=d["code"], name=d["name"], generated_at=d["generated_at"], source_note=d["source_note"],
                   missing=tuple(d.get("missing") or ()), masters=masters)


# ---------------------------------------------------------------------------
# 给模型的材料
# ---------------------------------------------------------------------------


def _yi(v: float | None) -> str:
    return "—" if v is None else f"{v / 1e8:,.1f} 亿"


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v:.1f}%"


def _get(state: dict, dotted: str) -> str:
    cur = state
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return ""
        cur = cur.get(part)
    return cur if isinstance(cur, str) else ""


def report_excerpt(stored: dict | None) -> str:
    if not stored:
        return ""
    engine = stored.get("engine") or {}
    parts, used = [], 0
    for key, title in REPORT_SECTIONS:
        text = _get(engine, key).strip()
        if not text:
            continue
        text = text[:MAX_REPORT_SECTION] + ("……（后文省略）" if len(text) > MAX_REPORT_SECTION else "")
        block = f"### {title}\n{text}"
        if used + len(block) > MAX_REPORT_CHARS:
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def build_materials(pack: Pack, verdicts: dict, report_text: str = "") -> str:
    lines = [f"## 公司：{pack.name}（{pack.code}）", f"东财行业分类：{pack.em2016 or '未知'}"]
    if pack.chairman:
        lines.append(f"董事长：{pack.chairman}")
    lines.append(f"\n## 公司简介\n{pack.profile or '（没有取到）'}")
    if pack.business_scope:
        lines.append(f"经营范围：{pack.business_scope}")
    if pack.main_business:
        lines.append(f"\n## 主营构成（{pack.main_business_period}，占营收比例）")
        lines += [f"- {n}：{r:.1%}" for n, r in pack.main_business]
    if pack.years:
        lines.append("\n## 近年年报（新→旧）\n年份 | ROE | 毛利率 | 营收 | 营收同比 | 归母净利 | 净利同比 | 扣非净利 | 经营现金流 | 资产负债率")
        lines += [f"{y.year} | {_pct(y.roe)} | {_pct(y.gross_margin)} | {_yi(y.revenue)} | {_pct(y.revenue_yoy)} | "
                  f"{_yi(y.net_profit)} | {_pct(y.profit_yoy)} | {_yi(y.deduct_profit)} | {_yi(y.op_cash)} | "
                  f"{_pct(y.debt_ratio)}" for y in pack.years]
    lines.append("\n## 程序已计算好的量化条目（供参考，不要重新计算）")
    for m in MASTERS:
        for item in m.items:
            v = verdicts.get((m.key, item.key))
            if v is not None:
                lines.append(f"- {m.name}·{item.label}：{v.evidence}")
    if pack.holders_text:
        lines.append(f"\n## 股东户数、增减持与高管持股变动（获取时最新）\n{pack.holders_text}")
    if report_text:
        lines.append(f"\n## 研究报告节选（多智能体 AI 生成，可能有错误）\n{report_text}")
    if pack.missing:
        lines.append(f"\n（以下资料这次没有取到：{'、'.join(pack.missing)}）")
    return "\n".join(lines)


def build_messages(pack: Pack, verdicts: dict, report_text: str = "") -> list[tuple[str, str]]:
    checks = "\n".join(f"- {m.key}.{i.key}（{m.name}·{i.label}）：{i.question}" for m, i in qual_items())
    example = {
        "items": {f"{m.key}.{i.key}": {"status": "符合 / 部分符合 / 不符合 / 信息不足", "evidence": "依据"}
                  for m, i in qual_items()[:1]},
        "summaries": {m.key: "一句话概括（不超过 40 字，不含交易建议）" for m in MASTERS[:1]},
    }
    human = (
        f"# 材料\n\n{build_materials(pack, verdicts, report_text)}\n\n"
        f"# 需要你判断的条目\n\n{checks}\n\n"
        f"另外给每位（{'、'.join(f'{m.key}={m.name}' for m in MASTERS)}）写一句话概括：按他的原则，这家公司哪些方面符合、哪些不符合。\n\n"
        f"# 输出格式\n\n一个 JSON 对象，items 里必须包含上面全部 {len(qual_items())} 个条目，summaries 里包含全部 {len(MASTERS)} 位。格式示例：\n"
        f"{json.dumps(example, ensure_ascii=False)}"
    )
    return [("system", SYSTEM_PROMPT), ("human", human)]


# ---------------------------------------------------------------------------
# 解析与合成
# ---------------------------------------------------------------------------


def _clean_text(text: object, limit: int) -> str | None:
    """限长、去掉 Markdown / HTML 符号；含交易建议或冒充本人时返回 None。"""
    s = " ".join(str(text or "").split())
    s = re.sub(r"[<>*`#\[\]!|]", "", s)
    if not s:
        return ""
    if _BANNED.search(s):
        return None
    return s if len(s) <= limit else s[:limit] + "……"


def parse_reply(text: str) -> tuple[dict[str, tuple[str, str]], dict[str, str]]:
    """模型回复 → ({"buffett.moat": (status, evidence)}, {"buffett": 总结})。坏格式返回空。"""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}, {}
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return {}, {}
    if not isinstance(data, dict):
        return {}, {}
    wanted = {f"{m.key}.{i.key}" for m, i in qual_items()}
    items: dict[str, tuple[str, str]] = {}
    raw_items = data.get("items") if isinstance(data.get("items"), dict) else {}
    for key, val in raw_items.items():
        if key not in wanted or not isinstance(val, dict):
            continue
        status = STATUS_FROM_TEXT.get(str(val.get("status") or "").strip(), "unknown")
        evidence = _clean_text(val.get("evidence"), MAX_EVIDENCE)
        if evidence is None:
            items[key] = ("unknown", "（模型的说明里含有交易建议式的措辞，已隐藏）")
        else:
            items[key] = (status, evidence or "模型没有给出依据")
    summaries: dict[str, str] = {}
    raw_sum = data.get("summaries") if isinstance(data.get("summaries"), dict) else {}
    for m in MASTERS:
        s = _clean_text(raw_sum.get(m.key), MAX_SUMMARY)
        if s:
            summaries[m.key] = s
    return items, summaries


def level_of(statuses: list[str]) -> str:
    known = [SCORES[s] for s in statuses if s in SCORES]
    if len(known) < math.ceil(len(statuses) / 2):
        return "unknown"
    ratio = sum(known) / len(known)
    return "high" if ratio >= 0.75 else "mid" if ratio >= 0.45 else "low"


def assemble(pack: Pack, verdicts: dict, items: dict, summaries: dict, *, generated_at: str,
             source_note: str) -> MastersResult:
    masters = []
    for m in MASTERS:
        rows = []
        for i in m.items:
            if i.kind == "quant":
                v = verdicts.get((m.key, i.key)) or quant.Verdict("unknown", "没有计算结果")
                status, evidence = v.status, v.evidence
            else:
                status, evidence = items.get(f"{m.key}.{i.key}", ("unknown", "模型没有给出判断"))
            rows.append(ItemResult(i.key, i.label, i.kind, status, evidence))
        masters.append(MasterResult(m.key, m.name, m.emoji, level_of([r.status for r in rows]),
                                    summaries.get(m.key, ""), tuple(rows)))
    return MastersResult(code=pack.code, name=pack.name, generated_at=generated_at, source_note=source_note,
                         missing=pack.missing, masters=tuple(masters))
