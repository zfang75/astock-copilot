"""保持登录用的两个服务端接口（挂在 ``st.App`` 上，与页面同一进程）。

- ``GET /family-auth/remember?code=…``：一次性交接码换长期令牌，写 HttpOnly Cookie，跳回首页。
- ``GET /family-auth/logout``：作废 Cookie 里的令牌并删除 Cookie，跳回首页。

只有服务端能写这个 Cookie：页面里的脚本读不到也改不了（HttpOnly），模型输出里即使混进了
脚本也偷不走登录凭证。Secure 在 localhost 以外一律开启；SameSite=Lax 让从微信 / 书签打开时
仍然带上 Cookie，又不会在别的网站发起的请求里带上。
"""

from __future__ import annotations

import threading

from starlette.requests import Request
from starlette.responses import RedirectResponse
from starlette.routing import Route

from family_app.auth.remember import COOKIE_NAME, RememberService

REMEMBER_PATH = "/family-auth/remember"
LOGOUT_PATH = "/family-auth/logout"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

_service: RememberService | None = None
_service_lock = threading.Lock()


def get_service() -> RememberService:
    """接口用的 RememberService（数据库与页面共用同一个文件；交接码共用进程内的仓库）。"""
    global _service
    with _service_lock:
        if _service is None:
            from dotenv import load_dotenv

            from family_app.auth.service import AuthService
            from family_app.database.session import Database
            from family_app.settings import PROJECT_ROOT

            # 与页面（services.build_services）一样读 .env，保证两边用同一个数据库与同样的天数
            load_dotenv(PROJECT_ROOT / ".env", override=False)
            db = Database.from_settings()
            db.create_all()
            _service = RememberService(db, AuthService(db))
        return _service


def set_service(service: RememberService | None) -> None:
    """测试用。"""
    global _service
    with _service_lock:
        _service = service


def _secure(request: Request) -> bool:
    return (request.url.hostname or "") not in _LOCAL_HOSTS


def _home() -> RedirectResponse:
    resp = RedirectResponse("/", status_code=303)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def remember(request: Request) -> RedirectResponse:
    svc = get_service()
    resp = _home()
    raw = svc.redeem_handoff(request.query_params.get("code", ""), request.headers.get("user-agent", ""))
    if raw:
        resp.set_cookie(COOKIE_NAME, raw, max_age=svc.max_age_seconds, path="/",
                        httponly=True, secure=_secure(request), samesite="lax")
    return resp


def logout(request: Request) -> RedirectResponse:
    get_service().revoke(request.cookies.get(COOKIE_NAME))
    resp = _home()
    resp.delete_cookie(COOKIE_NAME, path="/", httponly=True, secure=_secure(request), samesite="lax")
    return resp


routes = [
    Route(REMEMBER_PATH, remember, methods=["GET"]),
    Route(LOGOUT_PATH, logout, methods=["GET"]),
]
