"""研究引擎配置：模型来自环境变量，结果与记忆按用户隔离。

家庭版的模型由管理员在服务器 ``.env`` 里统一配置，家人在页面上不选模型、
也看不到 API Key：

- ``FAMILY_LLM_PROVIDER``（默认 ``openai``）
- ``FAMILY_DEEP_MODEL``（默认 ``gpt-5.4``）
- ``FAMILY_QUICK_MODEL``（默认 ``gpt-5.4-mini``）
- ``BACKEND_URL``（可选，第三方网关；与原项目同名）
- API Key 沿用原项目的环境变量（OpenAI 用 ``OPENAI_API_KEY``）

与原版 Web 的区别（见 docs/family_app/PHASE1_REVIEW.md 问题 5）：
- ``results_dir`` / ``memory_log_path`` 指向用户私有目录，A 的过往决策不会注入 B 的分析；
- 关闭断点续跑：原项目断点按「股票 + 日期」区分，两个人研究同一只股票会串。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping

from family_app.settings import FamilySettings

DEFAULT_PROVIDER = "openai"
DEFAULT_DEEP_MODEL = "gpt-5.4"
DEFAULT_QUICK_MODEL = "gpt-5.4-mini"


@dataclass(frozen=True)
class ModelChoice:
    provider: str
    deep_model: str
    quick_model: str
    backend_url: str | None
    # DeepSeek 思考模式按档设置："enabled" / "disabled" / None（沿用 DeepSeek 默认：开启）
    quick_thinking: str | None = None
    deep_thinking: str | None = None


def load_model_choice(env: Mapping[str, str] | None = None) -> ModelChoice:
    env = os.environ if env is None else env

    def get(name: str, default: str) -> str:
        return (env.get(name) or "").strip() or default

    def thinking(name: str) -> str | None:
        value = (env.get(name) or "").strip().lower()
        if not value:
            return None
        if value not in ("enabled", "disabled"):
            raise ValueError(f"{name} 只能是 enabled 或 disabled，收到 {value!r}")
        return value

    return ModelChoice(
        provider=get("FAMILY_LLM_PROVIDER", DEFAULT_PROVIDER).lower(),
        deep_model=get("FAMILY_DEEP_MODEL", DEFAULT_DEEP_MODEL),
        quick_model=get("FAMILY_QUICK_MODEL", DEFAULT_QUICK_MODEL),
        backend_url=(env.get("BACKEND_URL") or "").strip() or None,
        quick_thinking=thinking("FAMILY_DEEPSEEK_QUICK_THINKING"),
        deep_thinking=thinking("FAMILY_DEEPSEEK_DEEP_THINKING"),
    )


def build_engine_config(settings: FamilySettings, user_id: int, models: ModelChoice) -> dict[str, Any]:
    """一次研究的 TradingAgentsGraph 配置（覆盖项字典，其余取 DEFAULT_CONFIG）。"""
    from tradingagents.default_config import DEFAULT_CONFIG

    user_dir = settings.user_dir(user_id)  # 只接受正整数，防路径穿越
    config = DEFAULT_CONFIG.copy()
    config.update(
        {
            "llm_provider": models.provider,
            "deep_think_llm": models.deep_model,
            "quick_think_llm": models.quick_model,
            "backend_url": models.backend_url,
            # 只在 provider 为 deepseek 时生效（TradingAgentsGraph._deepseek_thinking_kwargs）
            "deepseek_quick_thinking": models.quick_thinking,
            "deepseek_deep_thinking": models.deep_thinking,
            # 与原版 Web（web/app.py 的 _build_config）相同的数据源
            "data_vendors": {
                "core_stock_apis": "a_stock",
                "technical_indicators": "a_stock",
                "fundamental_data": "a_stock",
                "news_data": "a_stock",
                "signal_data": "a_stock",
            },
            "max_debate_rounds": 1,
            "max_risk_discuss_rounds": 1,
            "output_language": "Chinese",
            "checkpoint_enabled": False,
            "results_dir": str(user_dir / "research_logs"),
            "memory_log_path": str(user_dir / "memory" / "trading_memory.md"),
            # 行情缓存可以共享（公开数据，不含个人信息）
            "data_cache_dir": str(settings.data_dir / "engine_cache"),
        }
    )
    return config
