"""使用临时用户目录验证单元边界，不启用166真实开机服务。"""

import subprocess
from pathlib import Path
import pytest
from backend import autostart


def test_autostart_uses_only_user_unit_and_preserves_secrets(tmp_path, monkeypatch):
    """单元只含凭据文件路径；仅调用systemctl --user，不含sudo或真实密钥。"""
    calls = []
    monkeypatch.setattr(autostart, "support", lambda: {"supported": True})
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(autostart.subprocess, "run", lambda command, **kwargs: calls.append(command) or subprocess.CompletedProcess(command, 0))
    autostart.set_enabled(True)
    unit = tmp_path / ".config/systemd/user" / autostart.UNIT
    assert unit.exists()
    assert 'EnvironmentFile=' in unit.read_text()
    assert 'backend.boot' in unit.read_text()
    assert calls == [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", autostart.UNIT]]


def test_autostart_refuses_to_replace_custom_unit(tmp_path, monkeypatch):
    """已有不同配置视为用户有效修改，不自动覆盖。"""
    monkeypatch.setattr(autostart, "support", lambda: {"supported": True})
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    path = tmp_path / ".config/systemd/user" / autostart.UNIT
    path.parent.mkdir(parents=True)
    path.write_text("user custom service")
    with pytest.raises(ValueError, match="拒绝覆盖"):
        autostart.set_enabled(True)
    assert path.read_text() == "user custom service"


def test_autostart_refuses_missing_linger(monkeypatch):
    """不能把未启用Linger的登录启动当成开机启动。"""
    monkeypatch.setattr(autostart, "support", lambda: {"supported": False, "reason": "Linger未启用"})
    with pytest.raises(ValueError, match="Linger"):
        autostart.set_enabled(True)
