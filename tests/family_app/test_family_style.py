"""family_app.ui.style：转义、涨跌标记、进度条状态、图表。"""

from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from family_app.ui import style

D = Decimal


def _contrast(fg: str, bg: str) -> float:
    """WCAG 对比度（不用被测代码推算）。"""
    def lum(h):
        c = [int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(fg), lum(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_change_html_always_has_arrow_and_sign():
    assert style.change_html("+5.45%", D("0.0545")) == '<span class="fa-up">▲ +5.45%</span>'
    assert style.change_html("-4.50%", D("-0.045")) == '<span class="fa-down">▼ -4.50%</span>'
    assert style.change_html("0.00%", D("0")) == '<span class="fa-flat">0.00%</span>'
    assert style.change_html("—", None) == '<span class="fa-flat">—</span>'


def test_change_html_escapes():
    assert "<script>" not in style.change_html("<script>", D("1"))


def test_table_colors_follow_arrows():
    df = pd.DataFrame({"浮动盈亏": ["▲ +751.00", "▼ -1,110.00", "0.00"], "股票": ["a", "b", "c"]})
    html = style.style_change_columns(df, ["浮动盈亏", "不存在的列"]).to_html()
    assert style.UP in html and style.DOWN in html


@pytest.mark.parametrize(
    "value,limit,state",
    [("0.10", "0.30", "在上限以内"), ("0.24", "0.30", "接近上限"), ("0.30", "0.30", "接近上限"), ("0.31", "0.30", "超过上限")],
)
def test_meter_state(value, limit, state):
    color, icon, text = style.meter_state(D(value), D(limit))
    assert text == state and icon  # 状态总是配图标和文字，不只靠颜色


def test_share_chart_builds_single_color_bars_with_limit_rule():
    chart = style.share_bar_chart([("贵州茅台", 59.4, "x"), ("宁德时代", 30.6, "y")], 30.0, "单只上限 30%")
    spec = chart.to_dict()
    marks = [layer["mark"]["type"] if isinstance(layer["mark"], dict) else layer["mark"] for layer in spec["layer"]]
    assert marks == ["bar", "text", "rule", "text"]
    bar = spec["layer"][0]["mark"]
    assert bar["color"] == style.SERIES and bar["cornerRadiusEnd"] == 4


def test_user_text_is_escaped_in_rendered_html():
    """显示名称、股票名来自用户输入，嵌进 HTML 前必须转义。"""
    script = (
        "from family_app.ui import style\n"
        "style.inject_css()\n"
        "style.tiles([style.Tile('<img src=x onerror=alert(1)>', '<b>1</b>')])\n"
        "style.card('<script>alert(1)</script>', '')\n"
        "from decimal import Decimal\n"
        "style.meter('<i>名</i>', Decimal('0.5'), Decimal('0.3'), '50%', '30%')\n"
    )
    at = AppTest.from_string(script, default_timeout=30).run()
    html = " ".join(str(m.value) for m in at.markdown)
    assert "<img src=x" not in html and "<script>alert" not in html and "<i>名</i>" not in html
    assert "&lt;img src=x" in html and "&lt;script&gt;" in html


def test_blessing_only_on_login_and_footer_with_readable_gold():
    from family_app.ui import components, style

    # 金色在页面底色上的对比度达到小字可读的标准（≥4.5:1），且不是涨跌用的红 / 绿
    assert style.BLESSING not in (style.UP, style.DOWN)
    assert _contrast(style.BLESSING, style.PAGE) >= 4.5
    assert "fa-blessing" in style._CSS
    src = (Path(components.__file__)).read_text(encoding="utf-8")
    assert "blessing(footer_blessing_text())" in src
    # 不放在报告、持仓、风险页：只有登录页与页脚用到
    views = Path(components.__file__).with_name("views")
    users = sorted(p.name for p in views.glob("*.py") if "blessing(" in p.read_text(encoding="utf-8"))
    assert users == ["login.py"]


def test_blessings_rotate_per_session_and_stay_stable():
    """每个新会话随机 3 句（互不重复、都来自候选列表）；同一会话里多次渲染不变；登录页与页脚是同一组。"""
    from family_app.ui import components

    script = "\n".join([
        "import streamlit as st",
        "from family_app.ui import components as c",
        "st.write('LOGIN=' + c.login_blessing_text())",
        "st.write('FOOT=' + c.footer_blessing_text())",
    ])
    seen = set()
    for _ in range(12):
        at = AppTest.from_string(script).run()
        first = [m.value for m in at.markdown]
        at.run()
        assert [m.value for m in at.markdown] == first  # 同一会话不变
        login = first[0].removeprefix("LOGIN=愿大家：").split("，")
        foot = first[1].removeprefix("FOOT=").split(" · ")
        assert login == foot and len(set(foot)) == 3 and set(foot) <= set(components.BLESSINGS)
        seen.add(tuple(foot))
    assert len(seen) > 1  # 换了会话会换一组（12 次全部相同的概率约为 0）

