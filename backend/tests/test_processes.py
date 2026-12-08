"""Linux 真实子进程测试，任务仅为临时等待进程，不加载或伪造模型。"""

import json
import os
import sys
import time
import psutil
import pytest
from backend import manager
from backend.settings import settings

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="生产进程控制针对 Linux")


@pytest.fixture
def process_workspace(tmp_path, monkeypatch):
    """用独立目录保存进程记录和日志。"""
    for name in ("run", "logs"):
        path = tmp_path / name
        path.mkdir()
        monkeypatch.setattr(settings, name, path)
    yield tmp_path
    for path in settings.run.glob("*.json"):
        if path.name.endswith("-job.json") or ".child." in path.name or ".result." in path.name:
            continue
        manager.terminate_record(path)


def wait_until(predicate, timeout=5):
    """短时间轮询真实进程结果；超时给出测试失败。"""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("进程条件未在超时前满足")


def launch_waiter():
    """通过生产 worker 启动只打印一行并等待的无害测试进程。"""
    manager.launch_worker("test", [sys.executable, "-u", "-c", "import time; print('fixture ready', flush=True); time.sleep(60)"])
    child_path = settings.run / "test-job.child.json"
    return wait_until(lambda: manager.identity(child_path))


def test_stop_terminates_actual_child(process_workspace):
    """停止 worker 时实际子进程也必须退出。"""
    child = launch_waiter()
    assert manager.terminate_record(settings.run / "test.json")
    assert child.status() == psutil.STATUS_ZOMBIE if child.is_running() else True
    assert not manager.terminate_record(settings.run / "test.json")


def test_parent_death_terminates_child(process_workspace):
    """worker 被强制结束时子进程应收到父死信号，避免遗留显存占用。"""
    child = launch_waiter()
    worker = manager.identity(settings.run / "test.json")
    worker.kill()
    worker.wait(5)
    wait_until(lambda: not child.is_running() or child.status() == psutil.STATUS_ZOMBIE)


def test_gateway_stop_preserves_separate_worker_group(process_workspace):
    """退出网关进程组时，它启动的独立任务进程组仍然存活。"""
    env = {"RUN_ROOT": str(settings.run), "LOG_ROOT": str(settings.logs)}
    code = (
        "from backend import manager; import sys,time; "
        "manager.launch_worker('independent', [sys.executable, '-c', 'import time; time.sleep(60)']); "
        "time.sleep(60)"
    )
    manager.launch_worker("test", [sys.executable, "-c", code], env)
    child = wait_until(lambda: manager.identity(settings.run / "independent-job.child.json"))
    assert manager.terminate_record(settings.run / "test.json")
    assert child.is_running() and child.status() != psutil.STATUS_ZOMBIE


def test_pid_reuse_record_rejected(process_workspace):
    """创建时间错误的 PID 记录不能控制当前真实进程。"""
    current = psutil.Process()
    record = settings.run / "wrong.json"
    record.write_text(json.dumps({"pid": current.pid, "created": current.create_time() - 10, "cmdline": current.cmdline()}))
    assert manager.identity(record) is None
    assert not manager.terminate_record(record)
