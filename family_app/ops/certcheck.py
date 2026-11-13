"""HTTPS 证书检查：按浏览器的方式验证证书（不关闭校验），报告还剩几天到期。

    python -m family_app.ops.certcheck            # 检查 FAMILY_DOMAIN 与 FAMILY_PUBLIC_IP
    python -m family_app.ops.certcheck jiatouyan.com 150.109.118.238

IP 证书（Let's Encrypt shortlived）只有约 6 天，Caddy 会在剩约 1/3 时自动续期；
剩不到 ``IP_WARN_DAYS`` 天说明续期没成功。域名证书 90 天，剩不到 ``DOMAIN_WARN_DAYS`` 天就要查。
任何一项不合格时退出码为 1，可以接 cron / 监控。
"""

from __future__ import annotations

import ipaddress
import os
import socket
import ssl
import sys
from dataclasses import dataclass
from datetime import datetime, timezone

IP_WARN_DAYS = 3.0
DOMAIN_WARN_DAYS = 14.0
TIMEOUT = 15.0


@dataclass
class CertStatus:
    target: str
    ok: bool
    days_left: float | None
    not_after: datetime | None
    issuer: str
    message: str


def is_ip(target: str) -> bool:
    try:
        ipaddress.ip_address(target)
        return True
    except ValueError:
        return False


def fetch_certificate(target: str, port: int = 443, timeout: float = TIMEOUT) -> dict:
    """完整校验（证书链 + 主机名 / IP）后返回对端证书。校验失败抛 ssl.SSLError。

    对 IP，Python 不发 SNI、按证书里的 IP 地址校验——和浏览器用 IP 访问时一样。
    """
    ctx = ssl.create_default_context()
    with socket.create_connection((target, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=target) as tls:
            return tls.getpeercert()


def check(target: str, now: datetime | None = None, fetch=fetch_certificate) -> CertStatus:
    now = now or datetime.now(timezone.utc)
    warn = IP_WARN_DAYS if is_ip(target) else DOMAIN_WARN_DAYS
    try:
        cert = fetch(target)
    except ssl.SSLCertVerificationError as e:
        return CertStatus(target, False, None, None, "", f"证书校验失败：{e.verify_message or e}")
    except (OSError, ssl.SSLError) as e:
        return CertStatus(target, False, None, None, "", f"连不上或 TLS 握手失败：{type(e).__name__}: {e}")
    not_after = datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), timezone.utc)
    issuer = ", ".join(v for rdn in cert.get("issuer", ()) for k, v in rdn if k in ("organizationName", "commonName"))
    days = (not_after - now).total_seconds() / 86400
    if days < warn:
        return CertStatus(target, False, days, not_after, issuer,
                          f"只剩 {days:.1f} 天（低于 {warn:g} 天），自动续期可能失败，请查看 Caddy 日志")
    return CertStatus(target, True, days, not_after, issuer, f"正常，还剩 {days:.1f} 天")


def default_targets(env=os.environ) -> list[str]:
    targets = []
    for key in ("FAMILY_DOMAIN", "FAMILY_PUBLIC_IP"):
        v = (env.get(key) or "").strip()
        if v and v != "localhost":
            targets.append(v)
    return targets


def main(argv: list[str] | None = None) -> int:
    targets = (argv if argv is not None else sys.argv[1:]) or default_targets()
    if not targets:
        print("没有要检查的地址：请在 .env 设置 FAMILY_DOMAIN / FAMILY_PUBLIC_IP，或在命令行给出。")
        return 2
    bad = 0
    for t in targets:
        s = check(t)
        mark = "✅" if s.ok else "❌"
        until = s.not_after.strftime("%Y-%m-%d %H:%M UTC") if s.not_after else "-"
        print(f"{mark} {t}：{s.message}（到期 {until}，签发方 {s.issuer or '-'}）")
        bad += not s.ok
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
