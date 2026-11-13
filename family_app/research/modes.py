"""研究模式：简单分析 / 深度分析。

- **简单**：原项目的 4 位核心分析师（技术面、情绪与资金、新闻、基本面），决策也用快速模型。
  少了政策、游资、解禁三位，数据调用与模型调用都更少，时间和费用明显下降。
- **深度**：7 位分析师全上（含 A 股特化的政策 / 游资 / 解禁），研究经理与投资组合经理用深度模型。

辩论、交易员、风控、最终决策这几个阶段两种模式都有，评级格式完全一样。
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from family_app.research.config import ModelChoice

ALL_ANALYSTS = ("market", "social", "news", "fundamentals", "policy", "hot_money", "lockup")
DECISION_STAGES = ("quality_gate", "debate", "trader", "risk", "pm")


@dataclass(frozen=True)
class ResearchMode:
    key: str
    label: str
    analysts: tuple[str, ...]
    use_deep_model: bool
    summary: str

    @property
    def stage_ids(self) -> list[str]:
        return [*self.analysts, *DECISION_STAGES]


QUICK = ResearchMode(
    "quick", "简单分析", ("market", "social", "news", "fundamentals"), False,
    "4 位核心分析师（技术面、情绪与资金、新闻、基本面）＋多空辩论和风控，决策用快速模型。",
)
DEEP = ResearchMode(
    "deep", "深度分析", ALL_ANALYSTS, True,
    "7 位分析师（另加政策、游资、解禁）＋多空辩论和风控，最终决策用深度模型。",
)
MODES = {m.key: m for m in (QUICK, DEEP)}
DEFAULT_MODE = DEEP.key


def get_mode(key: str | None) -> ResearchMode:
    """未知或空值按深度处理：旧报告没有 mode 字段，当时跑的就是深度配置。"""
    return MODES.get((key or "").strip().lower(), DEEP)


def models_for(mode: ResearchMode, models: ModelChoice) -> ModelChoice:
    """简单模式：深度那一档也用快速模型（以及快速模型的思考设置）。"""
    if mode.use_deep_model:
        return models
    return replace(models, deep_model=models.quick_model, deep_thinking=models.quick_thinking)
