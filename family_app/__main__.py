"""一键启动家投研 AI：``python -m family_app``（或安装后的 ``family-app`` 命令）。

带上家庭版需要的 Streamlit 启动参数——有些选项（工具栏）在页面代码里设置要到
第一次渲染之后才生效，必须在启动时传入：

- ``--client.toolbarMode minimal``：隐藏「Deploy」等开发者按钮
- ``--client.showErrorDetails none``：任何情况下都不向浏览器显示异常与堆栈
- ``--browser.gatherUsageStats false``：不向 Streamlit 发送使用统计

默认只监听本机 127.0.0.1。端口默认 8502，可用环境变量 ``FAMILY_PORT`` 修改；其余参数
原样透传并覆盖默认值，例如 ``python -m family_app --server.address 0.0.0.0``。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from family_app.ui.style import THEME_FLAGS

# asgi.py = 页面（ui/app.py）+ 保持登录用的服务端接口（st.App，streamlit run 会自动识别）
APP = Path(__file__).resolve().parent / "ui" / "asgi.py"


def build_command(argv: list[str] | None = None) -> list[str]:
    port = (os.environ.get("FAMILY_PORT") or "8502").strip()
    return [
        sys.executable, "-m", "streamlit", "run", str(APP),
        "--server.port", port,
        # 默认只监听本机：直接运行时是明文 HTTP，不应暴露给局域网 / 公网。
        # 容器里由 Dockerfile 传入 --server.address 0.0.0.0（放在后面，后者生效）
        "--server.address", "127.0.0.1",
        "--client.toolbarMode", "minimal",
        "--client.showErrorDetails", "none",
        "--browser.gatherUsageStats", "false",
        # 浅色主题：只通过启动参数设置，不改原项目共用的 .streamlit/config.toml
        *THEME_FLAGS,
        *(argv if argv is not None else sys.argv[1:]),
    ]


def main() -> None:
    raise SystemExit(subprocess.run(build_command()).returncode)


if __name__ == "__main__":
    main()
