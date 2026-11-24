"""服务器管理命令（只给能登录服务器的人用）。

    python -m family_app.auth.cli init-admin        # 系统里还没有任何用户时，创建第一个管理员
    python -m family_app.auth.cli create-user       # 开通用户账户（加 --admin 设为管理员）
    python -m family_app.auth.cli reset-password    # 忘记密码时重置（会让对方已有登录失效）
    python -m family_app.auth.cli list-users

密码一律交互式输入且不回显，不接受命令行参数——命令行参数会留在 shell 历史里。
"""

from __future__ import annotations

import typer

from family_app.auth.service import AuthError, AuthService
from family_app.database.session import Database

app = typer.Typer(add_completion=False, help="Family A-Share Copilot 账户管理")


def _service() -> AuthService:
    db = Database.from_settings()
    db.create_all()
    return AuthService(db)


def _prompt_password() -> str:
    return typer.prompt("密码（输入时不显示）", hide_input=True, confirmation_prompt="再输入一次")


def _fail(e: AuthError) -> None:
    typer.secho(f"失败：{e}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


@app.command("init-admin")
def init_admin(
    username: str = typer.Option(..., prompt="管理员用户名（小写字母/数字/下划线）"),
    display_name: str = typer.Option(..., prompt="显示名称"),
) -> None:
    """创建第一个管理员。系统里已经有用户时会拒绝。"""
    svc = _service()
    try:
        user = svc.bootstrap_admin(username, display_name, _prompt_password())
    except AuthError as e:
        _fail(e)
    typer.secho(f"已创建管理员 {user.username}（{user.display_name}）。", fg=typer.colors.GREEN)


@app.command("create-user")
def create_user(
    username: str = typer.Option(..., prompt="用户名（小写字母/数字/下划线）"),
    display_name: str = typer.Option(..., prompt="显示名称"),
    admin: bool = typer.Option(False, "--admin", help="设为管理员"),
) -> None:
    """开通用户账户（邀请制）。"""
    svc = _service()
    try:
        user = svc.create_user_as_operator(username, display_name, _prompt_password(), is_admin=admin)
    except AuthError as e:
        _fail(e)
    role = "管理员" if user.is_admin else "成员"
    typer.secho(f"已创建{role} {user.username}（{user.display_name}）。", fg=typer.colors.GREEN)


@app.command("reset-password")
def reset_password(username: str = typer.Option(..., prompt="要重置密码的用户名")) -> None:
    """重置密码，同时解除锁定。对方已有的登录会失效。"""
    svc = _service()
    try:
        svc.operator_reset_password(username, _prompt_password())
    except AuthError as e:
        _fail(e)
    typer.secho(f"已重置 {username.strip().lower()} 的密码。", fg=typer.colors.GREEN)


@app.command("list-users")
def list_users() -> None:
    """列出所有账户（不显示任何密码信息）。"""
    users = _service().operator_list_users()
    if not users:
        typer.echo("还没有任何用户。先运行 init-admin。")
        return
    for u in users:
        flags = [f for f, on in (("管理员", u.is_admin), ("已停用", not u.is_active), ("已锁定", u.locked)) if on]
        last = u.last_login_at.strftime("%Y-%m-%d %H:%M UTC") if u.last_login_at else "从未登录"
        typer.echo(f"{u.id:>3}  {u.username:<20} {u.display_name:<10} {' '.join(flags):<12} {last}")


if __name__ == "__main__":
    app()
