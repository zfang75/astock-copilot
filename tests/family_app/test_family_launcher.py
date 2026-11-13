"""python -m family_app：启动参数。"""

import sys

from family_app.__main__ import APP, build_command


def test_command_carries_safety_flags(monkeypatch):
    monkeypatch.delenv("FAMILY_PORT", raising=False)
    cmd = build_command([])
    assert cmd[:5] == [sys.executable, "-m", "streamlit", "run", str(APP)]
    pairs = dict(zip(cmd[5::2], cmd[6::2]))
    safety = {
        "--server.port": "8502",
        "--server.address": "127.0.0.1",
        "--client.toolbarMode": "minimal",
        "--client.showErrorDetails": "none",
        "--browser.gatherUsageStats": "false",
    }
    assert safety.items() <= pairs.items()
    # 主题只经启动参数设置，不改原项目的 .streamlit/config.toml
    assert pairs["--theme.base"] == "light" and pairs["--theme.primaryColor"] == "#256abf"
    assert APP.name == "asgi.py" and APP.exists()


def test_port_env_and_passthrough(monkeypatch):
    monkeypatch.setenv("FAMILY_PORT", " 9000 ")
    cmd = build_command(["--server.address", "0.0.0.0"])
    assert cmd[cmd.index("--server.port") + 1] == "9000"
    assert cmd[-2:] == ["--server.address", "0.0.0.0"]
