"""AI 历史准确率：报告评级之后，股价在 5 / 20 / 60 个交易日里实际怎么走。"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from family_app.database import repositories as repo
from family_app.track.outcomes import DEFAULT_HORIZON, HORIZONS, MIN_MEANINGFUL_SAMPLE, direction_hit, summarize
from family_app.track.prices import BENCHMARK_NAME
from family_app.ui import services as svc
from family_app.ui import style
from family_app.ui.components import bj_time, rating_text, safe_page
from tradingagents.agents.utils.rating import RATINGS_5_TIER

HORIZON_KEY = "track_horizon"
METHOD = (
    "口径：入场价为研究完成后的第一个收盘价（分析日 15:00 前完成取当天收盘，否则取下一个交易日），"
    f"出场价为之后第 N 个交易日的收盘价，均为前复权；超额收益 = 个股收益 − {BENCHMARK_NAME}同期收益。"
    "方向正确：积极 / 偏积极之后跑赢基准、偏谨慎 / 谨慎之后跑输基准；中性没有方向，不计入正确率。"
)
CAVEAT = "这不是回测：每条是一次判断在固定持有期后的表现，持有期互相重叠，没有仓位、交易成本和止损。"
MODE_NAMES = {"quick": "简单分析", "deep": "深度分析"}


def _pct(v: float | None, signed: bool = True) -> str:
    if v is None:
        return "—"
    return f"{v:+.1%}" if signed else f"{v:.0%}"


def _stats_row(label: str, g) -> dict:
    return {
        "分组": label,
        "已结算": g.count,
        "平均收益": _pct(g.avg_return),
        "平均超额": _pct(g.avg_alpha),
        "跑赢基准比例": _pct(g.outperform_rate, signed=False),
        "方向正确率": f"{_pct(g.direction_accuracy, signed=False)}（{g.directional_count} 条）" if g.directional_count else "—",
    }


def _platform(horizon: int) -> None:
    with svc.services().db.session() as s:
        rows = repo.platform_outcomes(s, horizon)
    summ = summarize([(r, m, float(a), float(b)) for r, m, a, b in rows], horizon)
    st.markdown("#### 全平台")
    st.caption("汇总所有用户的研究，只统计数字，不显示是谁、研究了哪只股票。")
    if summ.count == 0:
        st.info(f"还没有走完 {horizon} 个交易日持有期的研究。每份研究到期后会自动计入。")
        return
    o = summ.overall
    style.tiles([
        style.Tile("已结算的研究", f"{summ.count}"),
        style.Tile("方向正确率", _pct(o.direction_accuracy, signed=False), f"有方向的 {o.directional_count} 条"),
        style.Tile("平均超额收益", _pct(o.avg_alpha), tone=style.direction(o.avg_alpha)),
        style.Tile("跑赢基准比例", _pct(o.outperform_rate, signed=False)),
    ])
    if not summ.meaningful:
        st.warning(f"有方向的样本只有 {o.directional_count} 条，少于 {MIN_MEANINGFUL_SAMPLE} 条，上面的比率主要是噪音，不能据此判断准不准。",
                   icon="⚠️")
    table = [_stats_row(rating_text(k), summ.by_rating[k]) for k in RATINGS_5_TIER if summ.by_rating[k].count]
    st.markdown("**按评级**")
    st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
    if summ.monotonic is None:
        st.caption("五档评级还没有都积累到样本，暂不判断「评级越积极、超额越高」是否成立。")
    elif summ.monotonic:
        st.caption("五档评级的平均超额随评级单调排列：评级越积极，实际超额越高。")
    else:
        st.caption("五档评级的平均超额没有随评级单调排列：更积极的评级并没有带来更高的超额。")
    modes = [_stats_row(MODE_NAMES[m], g) for m, g in summ.by_mode.items() if g.count]
    if len(modes) > 1:
        st.markdown("**按分析模式**")
        st.dataframe(pd.DataFrame(modes), hide_index=True, width="stretch")


def _mine(user_id: int, horizon: int) -> None:
    with svc.services().db.session() as s:
        rows = repo.list_my_outcomes(s, user_id, horizon)
        pending = repo.count_my_pending_decisions(s, user_id, horizon)
        data = []
        for o, r in rows:
            raw, bench = float(o.raw_return), float(o.bench_return)
            hit = direction_hit(o.rating, raw - bench)
            data.append({
                "分析日": r.trade_date.isoformat(),
                "股票": f"{r.stock_name or r.code}（{r.code}）",
                "评级": rating_text(o.rating),
                "入场": f"{o.entry_date.isoformat()} {float(o.entry_price):,.2f}",
                "出场": f"{o.exit_date.isoformat()} {float(o.exit_price):,.2f}",
                "收益": style.change_plain(f"{raw:+.2%}", raw),
                BENCHMARK_NAME: f"{bench:+.2%}",
                "超额": style.change_plain(f"{raw - bench:+.2%}", raw - bench),
                "方向": "—" if hit is None else ("✅ 正确" if hit else "❌ 错误"),
            })
    st.markdown("#### 我的研究")
    if data:
        df = pd.DataFrame(data)
        st.dataframe(style.style_change_columns(df, ["收益", "超额"]), hide_index=True, width="stretch")
    else:
        st.caption(f"你的研究还没有走完 {horizon} 个交易日的。")
    if pending:
        st.caption(f"还有 {pending} 份研究的这个持有期没走完，到期后自动计入。")


@safe_page
def render() -> None:
    user = svc.require_user()
    tr = svc.services().track
    st.title("🎯 AI 历史准确率")
    st.caption(METHOD)
    st.caption(CAVEAT)
    if tr is None:
        st.info("这项统计暂时没有开启。")
        return
    tr.ensure_fresh()
    horizon = st.radio("持有期", options=list(HORIZONS), index=list(HORIZONS).index(DEFAULT_HORIZON), horizontal=True,
                       format_func=lambda h: f"{h} 个交易日", key=HORIZON_KEY)
    _platform(horizon)
    _mine(user.id, horizon)
    if tr.running:
        st.caption("正在后台用最新日线结算，稍后刷新可以看到新到期的结果。")
    elif tr.last_error:
        st.caption(tr.last_error)
    elif tr.last_run_at is not None:
        st.caption(f"上次结算：{bj_time(tr.last_run_at)}。数据：腾讯财经前复权日线、{BENCHMARK_NAME}指数。")
