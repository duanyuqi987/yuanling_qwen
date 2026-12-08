"""网关真实生命周期验收；只在推理尚未运行时执行，下载任务不受影响。"""

import json
import socket
import tempfile
import time
from pathlib import Path
import httpx
from . import manager, store
from .cli import control_server
from .settings import settings


def wait_for(predicate, timeout=10):
    """等待已启动服务的实际状态，超时明确失败。"""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if value := predicate():
            return value
        time.sleep(0.1)
    raise RuntimeError("生命周期检查超时")


def main():
    """检查幂等、停止、重新启动、真实异常退出恢复及端口冲突。"""
    store.initialize()
    if manager.identity(settings.run / "model.json") or manager.identity(settings.run / "model-job.child.json"):
        raise RuntimeError("推理正在运行，本检查拒绝中断模型")
    host = settings.host if settings.host != "0.0.0.0" else "127.0.0.1"
    url = f"http://{host}:{settings.port}/health"
    results = {}

    def healthy():
        """健康判断使用真实网络请求，不用进程存在代替就绪。"""
        try:
            return httpx.get(url, timeout=1, trust_env=False).status_code == 200
        except httpx.HTTPError:
            return False

    wait_for(healthy)
    before = manager.identity(settings.run / "manager.json")
    result = control_server("start")
    results["idempotent_start"] = result["state"] == "already_started" and manager.identity(settings.run / "manager.json").pid == before.pid
    control_server("stop")
    results["confirmed_stop"] = not manager.identity(settings.run / "manager.json") and not healthy()
    control_server("start")
    wait_for(healthy)
    results["restart"] = True
    child = wait_for(lambda: manager.identity(settings.run / "manager-job.child.json"))
    child.kill()
    wait_for(lambda: not manager.identity(settings.run / "manager.json"))
    results["abnormal_exit_detected"] = not healthy()
    control_server("start")
    wait_for(healthy)
    results["abnormal_exit_recovered"] = True
    old_run, old_port = settings.run, settings.port
    try:
        with tempfile.TemporaryDirectory(prefix="port-check-", dir=settings.data) as temp, socket.socket() as sock:
            settings.run = Path(temp)
            sock.bind(("0.0.0.0", 0))
            sock.listen()
            settings.port = sock.getsockname()[1]
            try:
                control_server("start")
                results["port_conflict"] = False
            except ValueError as error:
                results["port_conflict"] = "已占用" in str(error)
    finally:
        settings.run, settings.port = old_run, old_port
    (settings.data / "operations-check.json").write_text(json.dumps({"at": time.time(), "results": results}, ensure_ascii=False, indent=2))
    print(json.dumps(results, ensure_ascii=False, indent=2))
    if not all(results.values()):
        raise RuntimeError("生命周期检查有失败项")


if __name__ == "__main__":
    main()
