"""视觉样式：主题色、少量静态 CSS、可复用的展示组件。

配色依据 dataviz 规范并用其 validate_palette.js 验证（结果记录在
docs/family_app/UI_DESIGN.md）：

- 图表只用一种颜色（蓝 #2a78d6），条形图不靠颜色区分股票，名称直接标在旁边。
- 涨跌沿用 A 股习惯「红涨绿跌」，但红绿对红绿色弱几乎无法区分（验证 CVD ΔE 4.5），
  所以**涨跌一律同时带 ▲▼ 箭头和正负号**，颜色只是辅助，不能单独表达含义。
- 文字颜色对白底对比度都 ≥ 4.5:1；按钮用深一级的蓝 #256abf（白字 ≥ 4.5:1）。
- 状态色（正常 / 接近上限 / 超过上限）只用于状态，并且总是配图标和文字。

HTML 只用于这里写死的结构和样式；任何来自用户或数据的文字都经 ``html.escape``。
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Sequence

import streamlit as st

# ---- 颜色（浅色主题）----
PAGE = "#f9f9f7"
SURFACE = "#ffffff"
SURFACE_ALT = "#f1f0ec"
INK = "#0b0b0b"
INK_2 = "#52514e"
INK_MUTED = "#6b6a65"
HAIRLINE = "#e1e0d9"
AXIS = "#c3c2b7"
PRIMARY = "#256abf"          # 按钮、链接
SERIES = "#2a78d6"           # 图表唯一的数据色
SERIES_TRACK = "#cde2fb"     # 进度条底色（同色系浅一级）
UP = "#c62828"               # 涨 / 盈利（A 股红）
DOWN = "#1a7f37"             # 跌 / 亏损（A 股绿）
# 祝福语用的金色：不用红 / 绿，免得被读成涨跌信号。对页面底色对比度 4.8:1（小字需 ≥4.5）
BLESSING = "#8a6a14"
STATUS_WARNING = "#fab219"
STATUS_CRITICAL = "#d03b3b"
FONT = 'system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif'

# 家庭版启动参数里的主题（只影响家庭版，不改原项目 .streamlit/config.toml）
THEME_FLAGS: tuple[str, ...] = (
    "--theme.base", "light",
    "--theme.primaryColor", PRIMARY,
    "--theme.backgroundColor", PAGE,
    "--theme.secondaryBackgroundColor", SURFACE_ALT,
    "--theme.textColor", INK,
    "--theme.borderColor", HAIRLINE,
    "--theme.dataframeBorderColor", HAIRLINE,
    "--theme.dataframeHeaderBackgroundColor", SURFACE_ALT,
    "--theme.redColor", UP,
    "--theme.greenColor", DOWN,
    "--theme.linkColor", PRIMARY,
    "--theme.baseRadius", "0.6rem",
    "--theme.baseFontSize", "17",
    "--theme.showWidgetBorder", "true",
)

_CSS = f"""
<style>
.fa-tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; margin:4px 0 14px; }}
.fa-tile {{ background:{SURFACE}; border:1px solid {HAIRLINE}; border-radius:12px; padding:14px 16px; }}
.fa-tile .lbl {{ color:{INK_2}; font-size:0.85rem; margin-bottom:4px; }}
.fa-tile .val {{ color:{INK}; font-size:1.55rem; font-weight:600; line-height:1.25; }}
.fa-tile .sub {{ font-size:0.9rem; margin-top:2px; }}
.fa-tile .val.fa-up {{ color:{UP}; }}
.fa-tile .val.fa-down {{ color:{DOWN}; }}
.fa-up {{ color:{UP}; font-weight:600; }}
.fa-down {{ color:{DOWN}; font-weight:600; }}
.fa-flat {{ color:{INK_2}; }}
.fa-card {{ background:{SURFACE}; border:1px solid {HAIRLINE}; border-radius:12px; padding:14px 16px; margin:6px 0 12px; }}
.fa-card h4 {{ margin:0 0 6px; font-size:1.15rem; }}
.fa-muted {{ color:{INK_MUTED}; font-size:0.88rem; }}
.fa-pill {{ display:inline-block; padding:2px 10px; border-radius:999px; font-size:0.85rem; font-weight:600;
           background:{SURFACE_ALT}; color:{INK}; border:1px solid {HAIRLINE}; margin-right:6px; }}
.fa-pill.blue {{ background:#e8f1fc; color:#184f95; border-color:#cde2fb; }}
.fa-meter {{ margin:10px 0 14px; }}
.fa-meter .row {{ display:flex; justify-content:space-between; gap:8px; font-size:0.95rem; }}
.fa-meter .track {{ position:relative; height:10px; background:{SERIES_TRACK}; border-radius:999px; margin-top:6px; }}
.fa-meter .fill {{ position:absolute; left:0; top:0; bottom:0; border-radius:999px; }}
.fa-meter .limit {{ position:absolute; top:-4px; bottom:-4px; width:2px; background:{INK_2}; }}
.fa-meter .state {{ font-size:0.85rem; margin-top:4px; color:{INK_2}; }}
.fa-brand {{ font-size:2rem; font-weight:700; margin:0; }}
.fa-brand span {{ color:{PRIMARY}; }}
.fa-blessing {{ color:{BLESSING}; font-size:0.85rem; letter-spacing:0.08em; margin:2px 0 6px; }}
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def esc(text: object) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


# ---------------------------------------------------------------------------
# 涨跌文字：颜色 + 箭头 + 正负号，三者同时出现
# ---------------------------------------------------------------------------


def direction(value: Decimal | None) -> str:
    if value is None or value == 0:
        return "flat"
    return "up" if value > 0 else "down"


def change_html(value_text: str, value: Decimal | None) -> str:
    """``value_text`` 应已带正负号（例如 fmt_money(..., signed=True)）。"""
    d = direction(value)
    arrow = {"up": "▲ ", "down": "▼ ", "flat": ""}[d]
    return f'<span class="fa-{d}">{arrow}{esc(value_text)}</span>'


def change_plain(value_text: str, value: Decimal | None) -> str:
    """表格里用的纯文本版本（表格单元格不能放 HTML）。"""
    arrow = {"up": "▲ ", "down": "▼ ", "flat": ""}[direction(value)]
    return f"{arrow}{value_text}"


def style_change_columns(df, columns: Sequence[str]):
    """给表格里的涨跌列上色。依据是单元格里的 ▲▼，不是数值本身，与文字始终一致。"""

    def color(v: object) -> str:
        s = str(v)
        if s.startswith("▲"):
            return f"color: {UP}; font-weight: 600"
        if s.startswith("▼"):
            return f"color: {DOWN}; font-weight: 600"
        return ""

    present = [c for c in columns if c in df.columns]
    return df.style.map(color, subset=present) if present else df


# ---------------------------------------------------------------------------
# 数据卡片
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Tile:
    label: str
    value: str
    sub_html: str = ""   # 已经是安全 HTML（例如 change_html 的结果）
    tone: str = ""       # "up" / "down" / "flat"：按涨跌给数值着色（数值本身已带正负号）


def tiles(items: Iterable[Tile]) -> None:
    body = "".join(
        f'<div class="fa-tile"><div class="lbl">{esc(t.label)}</div>'
        f'<div class="val{(" fa-" + t.tone) if t.tone in ("up", "down") else ""}">{esc(t.value)}</div>'
        + (f'<div class="sub">{t.sub_html}</div>' if t.sub_html else "")
        + "</div>"
        for t in items
    )
    st.markdown(f'<div class="fa-tiles">{body}</div>', unsafe_allow_html=True)


def card(title: str, body_html: str = "") -> None:
    st.markdown(f'<div class="fa-card"><h4>{esc(title)}</h4>{body_html}</div>', unsafe_allow_html=True)


def pill(text: str, tone: str = "") -> str:
    return f'<span class="fa-pill {esc(tone)}">{esc(text)}</span>'


# ---------------------------------------------------------------------------
# 进度条：占比 vs 上限
# ---------------------------------------------------------------------------


def meter_state(value: Decimal, limit: Decimal) -> tuple[str, str, str]:
    """返回 (填充色, 图标, 文字)。接近 = 达到上限的 80%。"""
    if value > limit:
        return STATUS_CRITICAL, "⛔", "超过上限"
    if value >= limit * Decimal("0.8"):
        return STATUS_WARNING, "⚠️", "接近上限"
    return SERIES, "✓", "在上限以内"


def meter(label: str, value: Decimal, limit: Decimal, value_text: str, limit_text: str) -> None:
    color, icon, state = meter_state(value, limit)
    width = float(min(value, Decimal(1)) * 100)
    pos = float(min(limit, Decimal(1)) * 100)
    st.markdown(
        f'<div class="fa-meter"><div class="row"><span>{esc(label)}</span><b>{esc(value_text)}</b></div>'
        f'<div class="track" role="img" aria-label="{esc(label)} {esc(value_text)}，上限 {esc(limit_text)}，{state}">'
        f'<div class="fill" style="width:{width:.2f}%;background:{color}"></div>'
        f'<div class="limit" style="left:calc({pos:.2f}% - 1px)"></div></div>'
        f'<div class="state">{icon} {state}（上限 {esc(limit_text)}）</div></div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# 图表：单色横向条形图 + 上限线
# ---------------------------------------------------------------------------


def share_bar_chart(rows: Sequence[tuple[str, float, str]], limit_pct: float | None = None, limit_label: str = ""):
    """``rows`` = [(名称, 百分数, 提示文字)]。返回 Altair 图表，用 st.altair_chart 显示。

    规范要点：一种颜色；条形之间留间隙、末端 4px 圆角；数值直接标在条形末端；
    上限是一条细实线（不用虚线）；鼠标悬停有提示；所有数值在页面表格里也有。
    """
    import altair as alt
    import pandas as pd

    df = pd.DataFrame(rows, columns=["名称", "占比", "提示"]).sort_values("占比", ascending=False)
    df["标签"] = df["占比"].map(lambda v: f"{v:.1f}%")
    top = max([r[1] for r in rows] + [limit_pct or 0, 1])
    x_max = min(100.0, top * 1.18)
    y = alt.Y("名称:N", sort=None, title=None, axis=alt.Axis(labelLimit=140, labelFontSize=13, ticks=False, domain=False))
    x = alt.X("占比:Q", title=None, scale=alt.Scale(domain=[0, x_max]),
              axis=alt.Axis(format=".0f", labelExpr="datum.label + '%'", grid=True, tickCount=5, domain=False))
    bars = alt.Chart(df).mark_bar(color=SERIES, cornerRadiusEnd=4, height={"band": 0.62}).encode(
        y=y, x=x, tooltip=[alt.Tooltip("名称:N"), alt.Tooltip("提示:N", title="说明")]
    )
    labels = alt.Chart(df).mark_text(align="left", dx=6, color=INK_2, fontSize=13).encode(
        y=y, x=x, text="标签:N"
    )
    layers = [bars, labels]
    if limit_pct is not None:
        rule_df = pd.DataFrame({"上限": [limit_pct], "文字": [limit_label]})
        layers.append(alt.Chart(rule_df).mark_rule(color=INK_2, strokeWidth=1.5).encode(x="上限:Q"))
        layers.append(
            alt.Chart(rule_df).mark_text(align="left", dx=4, dy=-8, color=INK_2, fontSize=12, baseline="bottom")
            .encode(x="上限:Q", y=alt.value(0), text="文字:N")
        )
    height = max(90, 38 * len(rows) + 30)
    return (
        alt.layer(*layers)
        .properties(height=height)
        .configure(font=FONT, background=SURFACE)
        .configure_view(stroke=None)
        .configure_axis(gridColor=HAIRLINE, labelColor=INK_2, domainColor=AXIS)
    )
