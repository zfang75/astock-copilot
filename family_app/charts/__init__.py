"""个股图表：K 线与均线、成交量、近 5 年财务趋势、PE / PB 历史分位、同行对比。

取数在 ``data``（离线可测的解析 + 联网取数），画图在 ``figures``（纯 Altair，不联网）。
配色经 dataviz 的 validate_palette.js 验证，结论写在 ``figures`` 文件头。
"""
