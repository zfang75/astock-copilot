"""图表（Altair / Vega-Lite），纯函数：输入数据，返回图表对象，不联网。

配色（2026-11-23 用 dataviz 的 validate_palette.js 验证）：
- K 线红涨绿跌（A 股习惯）。红绿对红绿色弱几乎无法区分（CVD ΔE 4.5），所以**阳线空心、阴线实心**，
  不靠颜色单独表达涨跌；悬停提示里同时写「涨 / 跌」和带正负号的涨跌幅。
- 均线：MA20 蓝 #2a78d6 实线、MA60 深灰 #52514e 虚线。⚠️ 别用调色板第 2 色橙 #eb6834——
  它与 K 线红只差 ΔE 14.1（低于 15 的硬下限）、与绿的色弱 ΔE 3.8，叠在 K 线上分不清。
  两条均线另有线型差异、图例和线尾直接标注。
- 成交量单独一张图（不用双坐标轴），中性灰，与 K 线共用横轴和悬停十字线。
- 财务趋势：单位不同的指标各画一张小图，单一蓝色；估值图的分位线用灰色虚线并直接标注。
- 只有浅色主题：家庭版启动参数固定 ``--theme.base light``。每张图下面都有数据表。
"""

from __future__ import annotations

import altair as alt
import pandas as pd

from family_app.charts.data import MA_WINDOWS, Bar, ValuationPoint, moving_average
from family_app.ui import style

MA_COLORS = (style.SERIES, style.INK_2)
MA_DASH = ([1, 0], [6, 3])
VOLUME = style.INK_MUTED
GUIDE = style.AXIS
HEIGHT_PRICE = 360   # 铺满容器宽度时，高度含坐标轴
HEIGHT_VOLUME = 140
HEIGHT_SMALL = 210
Y_EXTENT = 56  # 纵轴标签区宽度（像素），K 线图与成交量图一致才能上下对齐


def _axis(**kw) -> alt.Axis:
    return alt.Axis(labelColor=style.INK_2, titleColor=style.INK_2, domainColor=style.AXIS, tickColor=style.AXIS,
                    gridColor=style.HAIRLINE, labelFont=style.FONT, titleFont=style.FONT, **kw)


def _config(chart):
    return (chart.configure_view(strokeWidth=0)
            .configure_legend(labelFont=style.FONT, titleFont=style.FONT, labelColor=style.INK_2, orient="top")
            .configure_title(font=style.FONT, color=style.INK, fontSize=14, anchor="start", frame="group"))


# ---------------------------------------------------------------------------
# K 线 + 成交量
# ---------------------------------------------------------------------------


def ohlc_frame(bars: list[Bar], days_shown: int | None = None) -> pd.DataFrame:
    closes = [b.close for b in bars]
    mas = {w: moving_average(closes, w) for w in MA_WINDOWS}
    rows = []
    for i, b in enumerate(bars):
        prev = bars[i - 1].close if i else None
        chg = (b.close / prev - 1) if prev else None
        rows.append({
            "日期": pd.Timestamp(b.day), "开盘": b.open, "收盘": b.close, "最高": b.high, "最低": b.low,
            "成交量（万手）": round(b.volume / 1e4, 2),
            "方向": "涨" if b.close > b.open else "跌" if b.close < b.open else "平",
            "涨跌幅": None if chg is None else round(chg * 100, 2),
            **{f"MA{w}": None if mas[w][i] is None else round(mas[w][i], 2) for w in MA_WINDOWS},
        })
    df = pd.DataFrame(rows)
    if days_shown is not None and not df.empty:
        df = df[df["日期"] >= df["日期"].max() - pd.Timedelta(days=days_shown)].reset_index(drop=True)
    return df


def kline(df: pd.DataFrame, width_px: float = 4.0):
    hover = alt.selection_point(fields=["日期"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    x = alt.X("日期:T", title=None, axis=_axis(format="%Y-%m-%d", labelAngle=0, grid=False, labelOverlap=True,
                                             tickCount=6))
    base = alt.Chart(df).encode(x=x)
    direction = alt.Scale(domain=["涨", "跌", "平"], range=[style.UP, style.DOWN, style.INK_MUTED])
    hollow = alt.Scale(domain=["涨", "跌", "平"], range=[style.SURFACE, style.DOWN, style.INK_MUTED])
    y = alt.Y("最低:Q", title="价格（元，前复权）", scale=alt.Scale(zero=False), axis=_axis(minExtent=Y_EXTENT))
    wick = base.mark_rule(strokeWidth=1).encode(y=y, y2="最高:Q", color=alt.Color("方向:N", scale=direction, legend=None))
    body = base.mark_bar(size=width_px, strokeWidth=1).encode(
        y="开盘:Q", y2="收盘:Q",
        fill=alt.Fill("方向:N", scale=hollow, legend=None),
        stroke=alt.Stroke("方向:N", scale=direction, legend=None))
    ma_cols = [f"MA{w}" for w in MA_WINDOWS]
    ma_scale = alt.Scale(domain=ma_cols, range=list(MA_COLORS))
    lines = base.transform_fold(ma_cols, as_=["均线", "值"]).mark_line(strokeWidth=2).encode(
        y="值:Q",
        color=alt.Color("均线:N", scale=ma_scale, title=None),
        strokeDash=alt.StrokeDash("均线:N", scale=alt.Scale(domain=ma_cols, range=list(MA_DASH)), legend=None))
    last = df.dropna(subset=ma_cols).tail(1)
    ends = alt.Chart(last).transform_fold(ma_cols, as_=["均线", "值"]).mark_text(
        align="left", dx=6, fontSize=12, font=style.FONT, color=style.INK_2).encode(x=x, y="值:Q", text="均线:N")
    tooltip = [alt.Tooltip("日期:T", format="%Y-%m-%d"), "方向:N", alt.Tooltip("涨跌幅:Q", format="+.2f", title="涨跌幅 %"),
               "开盘:Q", "收盘:Q", "最高:Q", "最低:Q", *[alt.Tooltip(f"{c}:Q") for c in ma_cols],
               alt.Tooltip("成交量（万手）:Q")]
    catcher = base.mark_rule(strokeWidth=10, opacity=0).encode(y="最低:Q", y2="最高:Q", tooltip=tooltip).add_params(hover)
    cross = base.mark_rule(color=style.INK_MUTED, strokeWidth=1).encode(
        opacity=alt.condition(hover, alt.value(0.6), alt.value(0))).transform_filter(hover)
    # K 线的「方向」配色与均线配色必须各用各的比例尺：共用时两者的取值会并成一个色板，均线被涂成红绿
    price = alt.layer(wick, body, lines, ends, cross, catcher).resolve_scale(
        color="independent", fill="independent", stroke="independent", strokeDash="independent",
    ).properties(height=HEIGHT_PRICE, width="container")

    vol = base.mark_bar(size=width_px, color=VOLUME, opacity=0.7).encode(
        y=alt.Y("成交量（万手）:Q", title="成交量（万手）", axis=_axis(tickCount=3, minExtent=Y_EXTENT)),
        tooltip=tooltip).properties(height=HEIGHT_VOLUME)
    volume = vol.properties(width="container")  # 单独一张图：悬停看提示（十字线参数只在 K 线图里）
    # 分成两张单图：Vega-Lite 只有单图能按容器铺满宽度（上下拼接时子图不会跟着变宽）。
    # 两张图横轴取值相同，纵轴标签区固定同宽（Y_EXTENT），所以日期上下对齐。
    return _config(price), _config(volume)


def candle_width(n_bars: int) -> float:
    """K 线实体宽度：按根数缩放，至少 1 像素（再窄就只剩影线了）。"""
    return max(1.0, min(8.0, 700.0 / max(n_bars, 1) * 0.6))


# ---------------------------------------------------------------------------
# 财务趋势（小多图）
# ---------------------------------------------------------------------------


FINANCE_METRICS = (
    ("营收（亿元）", "revenue", 1e8, "bar"),
    ("归母净利（亿元）", "net_profit", 1e8, "bar"),
    ("ROE（%）", "roe", 1, "line"),
    ("毛利率（%）", "gross_margin", 1, "line"),
    ("经营现金流（亿元）", "op_cash", 1e8, "bar"),
    ("资产负债率（%）", "debt_ratio", 1, "line"),
)


def finance_frame(years) -> pd.DataFrame:
    rows = []
    for y in sorted(years, key=lambda y: y.year):
        row = {"年份": str(y.year)}
        for title, attr, div, _ in FINANCE_METRICS:
            v = getattr(y, attr)
            row[title] = None if v is None else round(v / div, 2)
        rows.append(row)
    return pd.DataFrame(rows)


def finance_small_multiples(df: pd.DataFrame) -> list:
    """每个指标一张单图（铺满所在栏宽），由页面按栏排布：窄屏上自动叠成一列，不会溢出。

    最新一年的数值写在标题里，不画在柱子旁边（负值柱的标签会压在柱子上）。
    """
    charts = []
    for title, _, _, kind in FINANCE_METRICS:
        sub = df[["年份", title]].dropna()
        if sub.empty:
            continue
        last = sub.iloc[-1]
        base = alt.Chart(sub).encode(
            x=alt.X("年份:O", title=None, axis=_axis(labelAngle=0, grid=False)),
            tooltip=["年份:O", alt.Tooltip(f"{title}:Q", format=",.2f")])
        y = alt.Y(f"{title}:Q", title=None, axis=_axis(tickCount=4), scale=alt.Scale(zero=kind == "bar"))
        if kind == "bar":
            mark = base.mark_bar(color=style.SERIES, size=22, cornerRadiusEnd=4).encode(y=y)
        else:
            mark = alt.layer(base.mark_line(color=style.SERIES, strokeWidth=2).encode(y=y),
                             base.mark_point(color=style.SERIES, filled=True, size=64).encode(y=y))
        heading = alt.TitleParams(text=title, subtitle=f"{last['年份']} 年：{last[title]:,.1f}", frame="group",
                                  subtitleColor=style.INK_2, subtitleFont=style.FONT, subtitleFontSize=12)
        charts.append(_config(alt.layer(mark).properties(title=heading, height=HEIGHT_SMALL, width="container")))
    return charts


# ---------------------------------------------------------------------------
# 估值历史与分位
# ---------------------------------------------------------------------------


def valuation_frame(points: list[ValuationPoint], metric: str) -> pd.DataFrame:
    """非正值（亏损期的 PE、缺数据）留成空值：折线在这里断开，而不是跨过亏损期连成一条直线。"""
    col = "PE(TTM)" if metric == "pe" else "PB(MRQ)"
    rows = []
    for p in points:
        v = getattr(p, metric)
        rows.append({"日期": pd.Timestamp(p.day), col: v if v is not None and v > 0 else None})
    return pd.DataFrame(rows, columns=["日期", col])


def value_cap(values: list[float]) -> float | None:
    """纵轴上限：最高值超过 95% 分位的 1.5 倍时截断（一两天的极端值会把其余走势压成一条线）。"""
    vals = sorted(v for v in values if v is not None and v > 0)
    if len(vals) < 20:
        return None
    cap = vals[int(0.95 * (len(vals) - 1))] * 1.5
    return cap if vals[-1] > cap else None


def valuation_chart(df: pd.DataFrame, lines: dict[float, float], title: str, cap: float | None = None):
    col = df.columns[1]
    hover = alt.selection_point(fields=["日期"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    base = alt.Chart(df).encode(x=alt.X("日期:T", title=None, axis=_axis(format="%Y-%m", labelAngle=0, grid=False, tickCount=6)))
    scale = alt.Scale(zero=False, domainMax=cap) if cap else alt.Scale(zero=False)
    y = alt.Y(f"{col}:Q", title=col, scale=scale, axis=_axis())
    line = base.mark_line(color=style.SERIES, strokeWidth=2, clip=True, invalid="break-paths-show-domains").encode(y=y)
    layers = [line]
    if lines:
        guides = pd.DataFrame([{"值": v} for v in lines.values()])
        layers.append(alt.Chart(guides).mark_rule(color=GUIDE, strokeDash=[4, 4], strokeWidth=1).encode(y="值:Q"))
    last = df.dropna().tail(1)
    now_pt = alt.Chart(last).mark_point(color=style.SERIES, filled=True, size=70).encode(x="日期:T", y=f"{col}:Q")
    now_txt = alt.Chart(last).mark_text(align="right", dx=-8, dy=-10, fontSize=12, font=style.FONT,
                                        color=style.INK).encode(x="日期:T", y=f"{col}:Q",
                                                                text=alt.Text(f"{col}:Q", format=".2f"))
    pts = base.mark_point(opacity=0, size=200, clip=True).encode(
        y=y, tooltip=[alt.Tooltip("日期:T", format="%Y-%m-%d"), alt.Tooltip(f"{col}:Q", format=".2f")]).add_params(hover)
    cross = base.mark_rule(color=style.INK_MUTED, strokeWidth=1).transform_filter(hover)
    layers += [now_pt, now_txt, cross, pts]
    return _config(alt.layer(*layers).properties(title=title, height=260, width="container"))
