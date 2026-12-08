"""真实模型生命周期验收；需显式--confirm，期间会中断本项目的模型服务。"""

import argparse
import json
import socket
import time
from pathlib import Path
import httpx
from . import manager, store
from .settings import settings


def wait_for(predicate, seconds=120):
    """等待真实进程/健康状态，失败时保留现场而不伪造通过。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(1)
    raise RuntimeError("真实模型状态等待超时")


def run():
    """验证停止、端口冲突、注入资源不足、重启、真实SIGKILL及恢复。"""
    config = store.get_config()
    if not config or not manager.status()["ready"]:
        raise RuntimeError("模型尚未真实就绪，拒绝执行生命周期验收")
    if manager.active("acceptance"):
        raise RuntimeError("其他验收请求仍在运行，请等待完成")
    base = f"http://{settings.host}:{settings.port}"
    headers = {"Authorization": f"Bearer {settings.api_key}"}
    results = {"at": time.time(), "model_id": config.model_id, "config": config.model_dump(), "checks": {}}
    report = settings.data / "model-operations.json"
    checks = results["checks"]

    def save():
        """在每个阶段后落盘，不泄漏认证头或Cookie。"""
        report.write_text(json.dumps(results, ensure_ascii=False, indent=2))

    with httpx.Client(timeout=30, trust_env=False) as client:
        client.post(base + "/api/login", json={"password": settings.admin_password}).raise_for_status()
        if client.get(base + "/api/overview").json()["metrics"]["active_requests"]:
            raise RuntimeError("有真实对话请求在运行，拒绝中断")

        def probe(name):
            """健康恢复之后还必须通过真实推理，而不是只看进程存在。"""
            response = client.post(base + "/v1/chat/completions", headers=headers,
                                   json={"model": config.model_id, "messages": [{"role": "user", "content": "2加2等于几？只回答数字。"}], "max_tokens": 32, "reasoning_effort": "none"})
            response.raise_for_status()
            data = response.json()
            answer = data["choices"][0]["message"]["content"].strip()
            if answer != "4":
                raise RuntimeError(f"恢复后的真实推理未通过：{answer}")
            checks[name] = {"passed": True, "answer": answer, "usage": data.get("usage")}
            save()

        try:
            before = manager.status()
            results["initial_uptime"] = before["uptime"]
            manager.stop()
            checks["confirmed_stop"] = {"passed": not manager.active("model")}
            checks["models_empty_when_stopped"] = {"passed": client.get(base + "/v1/models", headers=headers).json()["data"] == []}
            save()
            with socket.socket() as blocker:
                blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                blocker.bind(("127.0.0.1", config.port))
                blocker.listen()
                try:
                    manager.start()
                    raise RuntimeError("真实端口冲突未被拒绝")
                except ValueError as error:
                    if "已占用" not in str(error):
                        raise
                    checks["model_port_conflict"] = {"passed": not manager.active("model"), "detail": str(error)}
            original = manager.memory_budget

            def insufficient(cfg, weights):
                """只注入资源探测输入，不分配或耗尽真实内存/显存。"""
                return original(cfg, weights, metrics={"memory": {"available": 1}, "gpus": [{"index": cfg.gpu_device, "free": 1}]})

            try:
                manager.memory_budget = insufficient
                try:
                    manager.start()
                    raise RuntimeError("注入内存不足未阻止启动")
                except ValueError as error:
                    if "小于" not in str(error):
                        raise
                    checks["insufficient_resources"] = {"passed": not manager.active("model"), "method": "向实际启动链路注入1字节资源输入，未消耗真实内存", "detail": str(error)}
            finally:
                manager.memory_budget = original
            save()
            manager.start()
            wait_for(lambda: manager.status()["ready"])
            probe("graceful_restart_inference")
            child = manager.identity(settings.run / "model-job.child.json")
            if not child or Path(child.exe()).resolve() != settings.llama:
                raise RuntimeError("模型子进程身份无法确认，拒绝故障注入")
            store.event("test", "人为SIGKILL本项目llama子进程以验证恢复；本次退出不代表OOM")
            results["intentionally_killed_pid"] = child.pid
            child.kill()
            failed = wait_for(lambda: manager.status() if manager.status()["state"] == "failed" else None, seconds=15)
            checks["abnormal_exit_detected"] = {"passed": True, "error": failed["error"], "reason": "本次为人为SIGKILL，非OOM判定"}
            checks["models_empty_after_crash"] = {"passed": client.get(base + "/v1/models", headers=headers).json()["data"] == []}
            save()
            manager.stop()
            manager.start()
            wait_for(lambda: manager.status()["ready"])
            probe("crash_recovery_inference")
            results["final_state"] = manager.status()["state"]
            save()
            if not all(item["passed"] for item in checks.values()):
                raise RuntimeError("至少一项生命周期检查失败")
            print(json.dumps(results, ensure_ascii=False, indent=2))
        except Exception as error:
            results["failure"] = str(error)
            save()
            # 尽量恢复本项目；资源保护仍然有效，不强制抢占资源。
            if not manager.active("model"):
                try:
                    manager.stop()
                    manager.start()
                except (ValueError, OSError) as recovery_error:
                    results["recovery_error"] = str(recovery_error)
                    save()
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="会中断本项目推理服务的真实模型生命周期验收")
    parser.add_argument("--confirm", action="store_true", required=True)
    parser.parse_args()
    run()
