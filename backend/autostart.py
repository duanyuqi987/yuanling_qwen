"""仅管理ps用户自己的项目启动单元；不使用sudo，不更改系统级服务。"""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from .settings import PROJECT

UNIT = "yuanling-qwen.service"


def support():
    """读取用户总线与Linger状态，区分开机启动和仅登录后启动。"""
    if sys.platform != "linux" or not shutil.which("systemctl") or not shutil.which("loginctl"):
        return {"supported": False, "reason": "当前平台没有用户级systemd"}
    try:
        linger = subprocess.run(["loginctl", "show-user", str(os.getuid()), "-p", "Linger", "--value"], capture_output=True, text=True, timeout=3)
        bus = subprocess.run(["systemctl", "--user", "is-system-running"], capture_output=True, text=True, timeout=3)
        if linger.stdout.strip() != "yes":
            return {"supported": False, "reason": "用户Linger未启用，需要管理员单独授权后才可保证未登录时启动"}
        if bus.stdout.strip() not in {"running", "degraded"}:
            return {"supported": False, "reason": "用户systemd总线不可用"}
        return {"supported": True, "reason": "用户级systemd可用，Linger已启用；无需sudo，可配置开机启动"}
    except (OSError, subprocess.SubprocessError):
        return {"supported": False, "reason": "无法读取用户级启动条件"}


def unit_text():
    """渲染只引用本项目解释器和目录的固定单元，不含凭据正文。"""
    return f'''# Managed by yuanling_qwen; credentials remain in .env
[Unit]
Description=Yuanling Qwen local model console

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory={PROJECT}
EnvironmentFile={PROJECT / '.env'}
ExecStart="{sys.executable}" -m backend.boot
ExecStop="{sys.executable}" -m backend.cli server stop
TimeoutStartSec=180
TimeoutStopSec=45
KillMode=control-group

[Install]
WantedBy=default.target
'''


def set_enabled(enabled: bool):
    """启停本项目的用户级开机链接；不启动/停止当前服务，不覆盖已有自定义单元。"""
    result = support()
    if enabled and not result["supported"]:
        raise ValueError(result["reason"])
    if not enabled and (sys.platform != "linux" or not shutil.which("systemctl")):
        return
    path = Path.home() / ".config/systemd/user" / UNIT
    text = unit_text()
    if path.exists() and path.read_text() != text:
        raise ValueError(f"已有不同的用户单元{path}，拒绝覆盖，请先人工核对")
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with path.open("x", encoding="utf-8") as handle:
                handle.write(text)
        try:
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("无法重新加载本用户的systemd配置") from error
    if path.exists():
        try:
            subprocess.run(["systemctl", "--user", "enable" if enabled else "disable", UNIT], check=True, capture_output=True, text=True, timeout=5)
        except subprocess.SubprocessError as error:
            raise ValueError("用户级启动配置失败，未更改当前推理进程；请查看systemctl --user状态") from error


def status():
    """返回可用条件和真实enabled状态，不根据SQLite配置推测系统单元状态。"""
    result = support()
    result["enabled"] = False
    if result["supported"]:
        try:
            check = subprocess.run(["systemctl", "--user", "is-enabled", UNIT], capture_output=True, text=True, timeout=3)
            result["enabled"] = check.returncode == 0 and check.stdout.strip() == "enabled"
        except (OSError, subprocess.SubprocessError):
            pass
    return result
