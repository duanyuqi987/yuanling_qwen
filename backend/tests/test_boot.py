"""用内存时钟验证开机期限；不启动真实系统单元或模型。"""

from types import SimpleNamespace
from backend import boot


def prepare(monkeypatch, enabled=True):
    """隔离持久化和进程调用，只让测试显式模拟时钟与资源结果。"""
    clock = SimpleNamespace(now=0.0)
    events = []
    monkeypatch.setattr(boot.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(boot.time, "sleep", lambda seconds: setattr(clock, "now", clock.now + seconds))
    monkeypatch.setattr(boot.store, "initialize", lambda: None)
    monkeypatch.setattr(boot.store, "get_config", lambda: SimpleNamespace(auto_start=enabled))
    monkeypatch.setattr(boot.store, "event", lambda *args: events.append(args))
    monkeypatch.setattr(boot.download, "verified", lambda: True)
    monkeypatch.setattr(boot, "control_server", lambda action: None)
    monkeypatch.setattr(boot, "console_ready", lambda: True)
    return clock, events


def test_resource_probe_time_counts_toward_deadline(monkeypatch):
    """每次慢GPU探测4秒也必须在总120秒内结束，保住已启动管理台。"""
    clock, events = prepare(monkeypatch)
    calls = []

    def slow_failure():
        """模拟超时资源探测，不产生任何真实GPU申请。"""
        clock.now += 4
        calls.append(clock.now)
        raise ValueError("模拟资源不足")

    monkeypatch.setattr(boot.manager, "start", slow_failure)
    boot.main()
    assert clock.now <= 120
    assert len(calls) < 24
    assert events[-1][0] == "error"


def test_console_is_ready_before_model_start(monkeypatch):
    """冷启动监听地址延迟时，先等管理台，后提交GPU加载。"""
    clock, events = prepare(monkeypatch)
    checks = []
    started = []
    monkeypatch.setattr(boot, "console_ready", lambda: checks.append(True) or len(checks) >= 3)
    monkeypatch.setattr(boot.manager, "start", lambda: started.append(clock.now))
    boot.main()
    assert started == [10]
    assert len(events) == 1


def test_disabled_autostart_does_not_load_model(monkeypatch):
    """默认关闭时只启动控制台，不因存在权重而申请GPU。"""
    prepare(monkeypatch, enabled=False)
    calls = []
    monkeypatch.setattr(boot.manager, "start", lambda: calls.append(True))
    boot.main()
    assert calls == []
