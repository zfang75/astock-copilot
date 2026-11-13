"""我的账户：修改密码、每日关注偏好、保持登录的设备。"""

from __future__ import annotations

import streamlit as st

from family_app.auth.passwords import MIN_PASSWORD_LENGTH
from family_app.auth.service import AuthError
from family_app.database import repositories as repo
from family_app.picks.preferences import (
    MAX_INDUSTRIES,
    MAX_LOT_AMOUNT,
    PICK_COUNTS,
    RISK_PROFILES,
    InvalidPreferences,
    build_preferences,
)
from family_app.picks.scoring import PROFILE_RULES
from family_app.picks.universe import industry_label
from family_app.ui import services as svc
from family_app.ui.auth_routes import LOGOUT_PATH
from family_app.ui.components import browser_go, safe_page


def _pick_preferences(user_id: int) -> None:
    s = svc.services()
    if s.picks is None:
        return
    st.markdown("#### 每日关注偏好")
    st.caption("首页「今日关注」按这里的设置，每天收盘后从市值前 1500 的公司里用规则筛选。只是研究候选，不是买入建议。")
    with s.db.session() as sess:
        prefs = repo.get_pick_preferences(sess, user_id)
    universe = s.picks.universe
    options = list(universe.industries()) if universe else []
    options += [i for i in prefs.industries if i not in options]  # 已选但今天不在名单里的也保留
    profiles = list(RISK_PROFILES)
    with st.form("pick_preferences"):
        risk = st.radio(
            "风险偏好", options=profiles, index=profiles.index(prefs.risk_profile), horizontal=True,
            format_func=RISK_PROFILES.get,
        )
        for key in profiles:
            st.caption(f"**{RISK_PROFILES[key]}**：{PROFILE_RULES[key]}")
        industries = st.multiselect(
            "关注方向（不选 = 不限行业）", options=options, default=list(prefs.industries),
            max_selections=MAX_INDUSTRIES, placeholder="选择行业", format_func=industry_label,
            select_all=False,  # 自带的「Select all」是英文，且全选等于不选
        )
        if not universe:
            st.caption("行业名单在今天的数据准备好后出现。")
        exclude_st = st.checkbox("排除 ST 股票", value=prefs.exclude_st)
        exclude_loss = st.checkbox("排除亏损公司", value=prefs.exclude_loss)
        exclude_growth = st.checkbox("排除创业板和科创板（涨跌幅可达 20%）", value=prefs.exclude_growth_boards)
        lot = st.number_input(
            "一手（100 股）最多多少钱（元，0 = 不限）", min_value=0, max_value=int(MAX_LOT_AMOUNT), step=1000,
            value=int(prefs.max_lot_amount or 0),
        )
        count = st.radio("每天关注几只", options=list(PICK_COUNTS), index=PICK_COUNTS.index(prefs.pick_count),
                         horizontal=True, format_func=lambda n: f"{n} 只")
        ok = st.form_submit_button("保存偏好")
    if ok:
        try:
            new = build_preferences(
                risk_profile=risk, industries=industries, exclude_st=exclude_st, exclude_loss=exclude_loss,
                exclude_growth_boards=exclude_growth, max_lot_amount=lot, pick_count=count,
            )
        except InvalidPreferences as e:
            st.error(str(e))
            return
        with s.db.session() as sess:
            repo.save_pick_preferences(sess, user_id, new)
        st.success("已保存。回到首页就能看到按新偏好筛出的结果。")


@safe_page
def render() -> None:
    user = svc.require_user()
    st.title("👤 我的账户")
    st.markdown(f"用户名：**{user.username}**　显示名称：**{user.display_name}**　{'（管理员）' if user.is_admin else ''}")

    _pick_preferences(user.id)

    st.markdown("#### 修改密码")
    st.caption(f"至少 {MIN_PASSWORD_LENGTH} 个字符。可以用一句好记的中文句子当密码，比纯数字更安全。")
    with st.form("change_password", clear_on_submit=True):
        old = st.text_input("原密码", type="password")
        new = st.text_input("新密码", type="password")
        again = st.text_input("再输入一次新密码", type="password")
        ok = st.form_submit_button("修改密码", type="primary")
    if ok:
        if new != again:
            st.error("两次输入的新密码不一致。")
            return
        try:
            updated = svc.services().auth.change_password(user, old, new)
        except AuthError as e:
            st.error(str(e))
            return
        svc.login(updated)
        st.success("密码已修改。所有设备（包括这台）下次打开都需要用新密码重新登录。")

    remember = svc.services().remember
    if remember.enabled:
        st.markdown("#### 保持登录的设备")
        n = remember.active_count(user.id)
        st.caption(f"目前有 {n} 台设备保持登录。手机丢了或在别人的设备上登录过，可以在这里让它们全部退出。")
        if st.button("退出所有设备（包括这台）", key="logout_everywhere"):
            had_cookie = bool(svc.request_cookie())
            remember.revoke_all(user.id)
            svc.logout("已在所有设备上退出登录。")
            if had_cookie:
                browser_go(LOGOUT_PATH, "退出")
                st.stop()
            st.rerun()
