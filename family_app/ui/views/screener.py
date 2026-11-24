"""选股器：自己设筛选条件和因子权重，在市值前 1500 的候选里筛选打分；可保存策略、导出 CSV。不调用模型。"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from family_app.database import repositories as repo
from family_app.picks.preferences import RISK_PROFILES
from family_app.picks.universe import industry_label
from family_app.screener.model import (
    DEFAULT_LIMIT,
    FACTORS,
    MAX_LIMIT,
    InvalidStrategy,
    Strategy,
    build_strategy,
    clean_name,
    run,
    template,
)
from family_app.ui import services as svc
from family_app.ui.components import safe_page

CURRENT_KEY = "screener_current"      # 当前策略（JSON）
VERSION_KEY = "screener_version"      # 载入策略后换一组控件 key，让控件显示载入的值
DIRECTIONS = {"不参与": 0, "越大越好": 1, "越小越好": -1}
NOTE = "研究候选的筛选工具，不是买入建议。财务指标为各公司最新一期报告（多为季度累计），报告期可能不同。"


def _current() -> Strategy:
    raw = st.session_state.get(CURRENT_KEY)
    if raw:
        try:
            return Strategy.from_json(raw)
        except (InvalidStrategy, ValueError):
            pass
    return template("balanced")


def _load(strategy: Strategy) -> None:
    st.session_state[CURRENT_KEY] = strategy.to_json()
    st.session_state[VERSION_KEY] = st.session_state.get(VERSION_KEY, 0) + 1


def _starter(user_id: int) -> None:
    with svc.services().db.session() as s:
        mine = [(r.id, r.name, r.config_json) for r in repo.list_strategies(s, user_id)]
    options = {f"模板：{RISK_PROFILES[k]}": ("template", k) for k in RISK_PROFILES}
    options.update({f"我的策略：{name}": ("mine", cfg) for _, name, cfg in mine})
    left, right = st.columns([3, 1], vertical_alignment="bottom")
    pick = left.selectbox("从模板或已保存的策略开始", list(options), index=None, placeholder="选择后点「载入」")
    if right.button("载入", width="stretch") and pick:
        kind, val = options[pick]
        try:
            _load(template(val) if kind == "template" else Strategy.from_json(val))
        except (InvalidStrategy, ValueError):
            st.error("这个策略的内容无法读取，可能是旧版本保存的。")
            return
        st.rerun()


def _form(cur: Strategy, industries: list[str]) -> Strategy | None:
    v = st.session_state.get(VERSION_KEY, 0)
    weights = {w.factor: w for w in cur.weights}
    with st.form("screener_form"):
        head = st.columns([2, 1.2, 1.2, 1.6, 1])
        for col, text in zip(head, ("因子", "最小", "最大", "打分", "权重")):
            col.caption(text)
        rows = {}
        for key, (name, unit, _) in FACTORS.items():
            c = st.columns([2, 1.2, 1.2, 1.6, 1], vertical_alignment="center")
            lo, hi = cur.ranges.get(key, (None, None))
            w = weights.get(key)
            c[0].markdown(f"{name}（{unit}）")
            rows[key] = (
                c[1].number_input(f"{name}最小", value=lo, label_visibility="collapsed", key=f"sc{v}_{key}_lo"),
                c[2].number_input(f"{name}最大", value=hi, label_visibility="collapsed", key=f"sc{v}_{key}_hi"),
                c[3].selectbox(f"{name}打分", list(DIRECTIONS), label_visibility="collapsed", key=f"sc{v}_{key}_dir",
                               index=0 if w is None else (1 if w.direction == 1 else 2)),
                c[4].number_input(f"{name}权重", min_value=1, max_value=100, step=5, label_visibility="collapsed",
                                  value=int(w.weight) if w else 10, key=f"sc{v}_{key}_w"),
            )
        a, b = st.columns(2)
        only = a.multiselect("只看这些行业（不选 = 不限）", industries, default=[i for i in cur.industries if i in industries],
                             format_func=industry_label, select_all=False, key=f"sc{v}_only")
        skip = b.multiselect("排除这些行业", industries, default=[i for i in cur.exclude_industries if i in industries],
                             format_func=industry_label, select_all=False, key=f"sc{v}_skip")
        c1, c2, c3, c4, c5 = st.columns(5, vertical_alignment="bottom")
        ex_st = c1.checkbox("排除 ST", value=cur.exclude_st, key=f"sc{v}_st")
        ex_gb = c2.checkbox("排除创业板 / 科创板", value=cur.exclude_growth_boards, key=f"sc{v}_gb")
        ex_held = c3.checkbox("排除我持有的", value=cur.exclude_held, key=f"sc{v}_held")
        one = c4.checkbox("每个行业只取一只", value=cur.one_per_industry, key=f"sc{v}_one")
        limit = c5.number_input("结果数量", min_value=1, max_value=MAX_LIMIT, value=cur.limit or DEFAULT_LIMIT,
                                key=f"sc{v}_limit")
        ok = st.form_submit_button("筛选", type="primary")
    if not ok:
        return None
    try:
        strategy = build_strategy(
            ranges={k: (lo, hi) for k, (lo, hi, _, _) in rows.items()},
            weights=[{"factor": k, "direction": DIRECTIONS[d], "weight": w} for k, (_, _, d, w) in rows.items()
                     if DIRECTIONS[d] != 0],
            industries=only, exclude_industries=skip, exclude_st=ex_st, exclude_growth_boards=ex_gb,
            exclude_held=ex_held, one_per_industry=one, limit=limit)
    except InvalidStrategy as e:
        st.error(str(e))
        return None
    st.session_state[CURRENT_KEY] = strategy.to_json()
    return strategy


def _results(user_id: int, strategy: Strategy, universe) -> None:
    with svc.services().db.session() as s:
        held = {h.code for h in repo.list_holdings(s, user_id)}
    passed, results = run(universe.stocks, strategy, held)
    st.markdown("#### 结果")
    if not results:
        st.info("没有公司同时满足这些条件，可以放宽一些。")
        return
    st.caption(f"{len(universe.stocks)} 家候选中有 {passed} 家通过筛选，显示前 {len(results)} 家。"
               + ("按得分排序（0～100，各因子在通过筛选的公司中的排名百分位加权）。" if strategy.weights else "没有设打分因子，按总市值排序。"))
    rows = []
    for i, r in enumerate(results, 1):
        s = r.stock
        rows.append({
            "排名": i, "代码": s.code, "名称": s.name, "行业": industry_label(s.industry),
            "收盘": s.price, "涨跌幅 %": None if s.change_pct is None else round(s.change_pct, 2), "PE(TTM)": None if s.pe_ttm is None else round(s.pe_ttm, 1),
            "PB": None if s.pb is None else round(s.pb, 2),
            "总市值（亿）": None if s.market_cap is None else round(s.market_cap / 1e8),
            "ROE %": s.roe, "营收同比 %": None if s.revenue_yoy is None else round(s.revenue_yoy, 1),
            "净利同比 %": None if s.profit_yoy is None else round(s.profit_yoy, 1),
            "报告期": s.report_date or "", **({"得分": r.score} if strategy.weights else {}),
        })
    df = pd.DataFrame(rows)
    st.dataframe(df, hide_index=True, width="stretch")
    st.download_button("导出 CSV（可用 Excel 打开）", data=df.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"选股结果_{universe.trade_date}.csv", mime="text/csv")


def _save_delete(user_id: int) -> None:
    st.markdown("#### 保存 / 删除策略")
    a, b = st.columns([3, 1], vertical_alignment="bottom")
    name = a.text_input("策略名称", placeholder="例如：低估值高 ROE", max_chars=20)
    if b.button("保存当前策略", width="stretch"):
        try:
            clean = clean_name(name)
            with svc.services().db.session() as s:
                repo.save_strategy(s, user_id, clean, _current().to_json())
        except (InvalidStrategy, repo.InputError) as e:
            st.error(str(e))
        else:
            st.success(f"已保存「{clean}」（同名会覆盖）。")
    with svc.services().db.session() as s:
        mine = {r.id: r.name for r in repo.list_strategies(s, user_id)}
    if mine:
        c, d = st.columns([3, 1], vertical_alignment="bottom")
        sid = c.selectbox("删除策略", list(mine), format_func=mine.get, index=None, placeholder="选择要删除的策略")
        if d.button("删除", width="stretch") and sid is not None:
            try:
                with svc.services().db.session() as s:
                    repo.delete_strategy(s, user_id, sid)
            except repo.NotFound as e:
                st.error(str(e))
            else:
                st.rerun()


@safe_page
def render() -> None:
    user = svc.require_user()
    st.title("🧮 选股器")
    picks = svc.services().picks
    if picks is None:
        st.info("候选数据暂时没有开启。")
        return
    picks.ensure_fresh()
    universe = picks.universe
    if universe is None:
        st.info("正在准备候选数据（市值前 1500 的公司），大约需要 1 分钟，稍后刷新页面。")
        return
    st.caption(f"候选：市值前 1500 的沪深 A 股（{universe.source}，{universe.trade_date} 收盘）。{NOTE}")
    _starter(user.id)
    submitted = _form(_current(), universe.industries())
    _results(user.id, submitted or _current(), universe)
    _save_delete(user.id)
