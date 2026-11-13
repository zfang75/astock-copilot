"""体验账户：创建（或恢复）一个给体验者用的普通成员账户，填入模拟持仓与自选股。

在服务器上运行（脚本不在镜像里，挂载进去）：

    docker compose -f docker-compose.family.yml run --rm -T -v $PWD/scripts:/scripts:ro \
        --entrypoint python family /scripts/seed_demo_account.py

- 账户不存在：新建，随机生成密码并**只打印这一次**。
- 账户已存在：只把持仓、自选股恢复成预设（体验者改乱了就再跑一次），密码不变；
  加 ``--new-password`` 才重置密码（会让已登录的体验者全部退出）。
- 成本价按运行时的实时行情乘以预设系数，所以总有赚有亏；取不到行情的股票用备用价。
- 只动这个账户自己的数据（仓储层按 user_id 过滤），不碰其他成员。
"""

from __future__ import annotations

import argparse
import secrets
import sys
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, "/app")

USERNAME = "demo_tester"
DISPLAY = "体验账户"

# 一线城市上班族的股票账户（市值约 35 万）：收息蓝筹打底，配一些消费、成长、周期和医药。
# (代码, 股数, 成本 = 现价 × 系数, 买入日期, 备注, 取不到行情时的备用价)
HOLDINGS = [
    ("600036", 1500, "0.89", date(2024, 3, 18), "工资卡在招行，买来长期收股息", "41"),
    ("600900", 2000, "0.85", date(2023, 9, 6), "每年分红，当成「类债券」", "29"),
    ("601318", 800, "1.15", date(2025, 2, 11), "以为见底了，结果还在套", "55"),
    ("000333", 400, "0.93", date(2024, 11, 22), "家里电器都是美的", "75"),
    ("300750", 100, "1.06", date(2026, 1, 8), "新能源龙头，跌了补过一次", "240"),
    ("002594", 300, "0.80", date(2024, 6, 3), "试驾之后买的", "300"),
    ("601899", 1500, "0.72", date(2024, 2, 27), "黄金铜都在涨，拿着没动", "18"),
    ("600276", 600, "1.10", date(2025, 7, 15), "创新药，等研发兑现", "55"),
    ("688981", 200, "0.97", date(2025, 10, 9), "国产芯片，仓位不大", "95"),
    ("000651", 500, "1.04", date(2025, 4, 2), "高股息家电", "40"),
]
WATCHLIST = [
    ("600309", "化工龙头，等回调"),
    ("000858", "白酒，比茅台便宜"),
    ("601012", "光伏，观察行业出清"),
]


def make_password() -> str:
    # 好念、好输：三组小写字母数字，用短横线分隔（约 77 位熵）
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(3))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--new-password", action="store_true", help="重置为新的随机密码（已登录的体验者会被退出）")
    args = ap.parse_args()

    from family_app.auth.remember import RememberService
    from family_app.auth.service import AuthService
    from family_app.database import repositories as repo
    from family_app.database.session import Database
    from family_app.market.quotes import QuoteService

    db = Database.from_settings()
    db.create_all()
    auth = AuthService(db)

    password = None
    with db.session() as s:
        existing = repo.get_user_by_username(s, USERNAME)
        user_id = existing.id if existing else None
    if user_id is None:
        password = make_password()
        user_id = auth.create_user_as_operator(USERNAME, DISPLAY, password).id
        print(f"已创建体验账户：用户名 {USERNAME}（显示名 {DISPLAY}，普通成员）")
    elif args.new_password:
        password = make_password()
        auth.operator_reset_password(USERNAME, password)
        RememberService(db, auth).revoke_all(user_id)
        print("已重置体验账户密码，所有设备上的登录已退出。")

    quotes = QuoteService()
    with db.session() as s:
        for h in repo.list_holdings(s, user_id):
            repo.delete_holding(s, user_id, h.id)
        for w in repo.list_watchlist(s, user_id):
            repo.remove_watch(s, user_id, w.id)

    total_cost = total_value = Decimal(0)
    print(f"{'代码':<8}{'名称':<8}{'股数':>6}{'现价':>10}{'成本':>10}  盈亏")
    for code, shares, factor, buy_date, note, fallback in HOLDINGS:
        q = quotes.get_quote(code)
        price = q.price if q.price is not None else Decimal(fallback)
        cost = (price * Decimal(factor)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        data = repo.parse_holding_input(code=code, name=q.name or "", shares=shares, avg_cost=cost,
                                        buy_date=buy_date, note=note)
        with db.session() as s:
            repo.add_holding(s, user_id, data)
        total_cost += cost * shares
        total_value += price * shares
        pnl = (price / cost - 1) * 100
        print(f"{code:<8}{(q.name or '?'):<8}{shares:>6}{price:>10}{cost:>10}  {pnl:+.1f}%"
              + ("" if q.price is not None else "（行情未取到，用了备用价）"))
    for code, note in WATCHLIST:
        q = quotes.get_quote(code)
        with db.session() as s:
            repo.add_watch(s, user_id, code, name=q.name or "", note=note)
    print(f"合计：市值约 {total_value:,.0f} 元，成本约 {total_cost:,.0f} 元，"
          f"浮动盈亏约 {total_value - total_cost:+,.0f} 元；自选股 {len(WATCHLIST)} 只。")
    if password:
        print(f"\n密码（只显示这一次，请妥善保存）：{password}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
