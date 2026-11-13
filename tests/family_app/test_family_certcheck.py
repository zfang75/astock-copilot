"""family_app.ops.certcheck：到期阈值、IP / 域名区分、校验失败与连接失败都判不合格。"""

import ssl
from datetime import datetime, timezone

from family_app.ops import certcheck

NOW = datetime(2026, 11, 13, 6, 0, tzinfo=timezone.utc)


def fake(not_after: str):
    cert = {"notAfter": not_after, "issuer": ((("organizationName", "Let's Encrypt"),), (("commonName", "YE2"),))}
    return lambda target: cert


def test_ip_uses_short_threshold():
    ok = certcheck.check("150.109.118.238", NOW, fake("Nov 19 21:47:59 2026 GMT"))
    assert ok.ok and 6 < ok.days_left < 7 and ok.issuer == "Let's Encrypt, YE2"
    low = certcheck.check("150.109.118.238", NOW, fake("Nov 15 06:00:00 2026 GMT"))
    assert not low.ok and "续期" in low.message  # 剩 2 天 < 3 天


def test_domain_uses_long_threshold():
    # 剩 10 天：对 IP 证书算正常，对域名证书已经该报警
    assert certcheck.check("150.109.118.238", NOW, fake("Nov 23 06:00:00 2026 GMT")).ok
    assert not certcheck.check("jiatouyan.com", NOW, fake("Nov 23 06:00:00 2026 GMT")).ok
    assert certcheck.check("jiatouyan.com", NOW, fake("Feb 11 04:46:20 2027 GMT")).ok


def test_verification_and_connection_failures_are_not_ok():
    def bad_verify(target):
        e = ssl.SSLCertVerificationError("x")
        e.verify_message = "certificate has expired"
        raise e

    def refused(target):
        raise ConnectionRefusedError(111, "refused")

    v = certcheck.check("jiatouyan.com", NOW, bad_verify)
    assert not v.ok and "校验失败" in v.message and "expired" in v.message
    c = certcheck.check("jiatouyan.com", NOW, refused)
    assert not c.ok and "连不上" in c.message


def test_default_targets_from_env():
    assert certcheck.default_targets({"FAMILY_DOMAIN": "jiatouyan.com", "FAMILY_PUBLIC_IP": " 150.109.118.238 "}) == [
        "jiatouyan.com", "150.109.118.238"]
    assert certcheck.default_targets({"FAMILY_DOMAIN": "localhost"}) == []


def test_main_exit_codes(monkeypatch, capsys):
    monkeypatch.setattr(certcheck, "check", lambda t: certcheck.CertStatus(t, t == "good", 5.0, NOW, "LE", "m"))
    assert certcheck.main(["good"]) == 0
    assert certcheck.main(["good", "bad"]) == 1
    assert certcheck.main([]) in (0, 1, 2)
