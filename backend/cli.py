"""脚本共用的受控命令行，不提供任意命令执行接口。"""

import argparse
import json
import os
import secrets
import sys
from . import download, manager, store
from .resources import port_available
from .settings import PROJECT, settings


def provision():
    """只在 .env 不存在时生成秘密；不打印秘密，不覆盖已有配置。"""
    path = PROJECT / ".env"
    if path.exists():
        print(".env 已存在，保持原配置")
        return
    content = (PROJECT / ".env.example").read_text(encoding="utf-8")
    content = content.replace("ADMIN_PASSWORD=\n", f"ADMIN_PASSWORD={secrets.token_urlsafe(24)}\n")
    content = content.replace("API_KEY=\n", f"API_KEY=yl-{secrets.token_urlsafe(36)}\n")
    content = content.replace("/home/ps/yuanling_qwen", str(PROJECT))
    with path.open("x", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(path, 0o600)
    print("已生成 .env（权限 600）；管理密码与 API Key 请在服务器读取")


def control_server(action):
    """幂等管理网关进程；停止网关前先停止其受控推理进程。"""
    if action in {"stop", "restart"}:
        manager.stop()
        with manager.operation_lock():
            manager.terminate_record(settings.run / "manager.json")
        if action == "stop":
            return {"state": "stopped"}
    with manager.operation_lock():
        if manager.identity(settings.run / "manager.json"):
            return {"state": "already_started"}
        if manager.active("manager"):
            raise ValueError("网关子进程尚未退出，请先执行stop-server")
        if not port_available(settings.port, settings.host):
            raise ValueError(f"管理端口 {settings.port} 已占用")
        if len(settings.admin_password) < 12 or len(settings.api_key) < 24:
            raise ValueError(".env 缺少有效管理密码或 API Key")
        command = [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", settings.host, "--port", str(settings.port), "--no-access-log"]
        pid = manager.launch_worker("manager", command)
        return {"state": "starting", "pid": pid, "host": settings.host, "port": settings.port}


def main():
    """执行脚本白名单任务，失败时返回非零退出码。"""
    parser = argparse.ArgumentParser(description="Qwen4 本地模型管理")
    parser.add_argument("command", choices=["provision", "server", "model", "status", "download", "verify"])
    parser.add_argument("action", nargs="?", default="start", choices=["start", "stop", "restart"])
    args = parser.parse_args()
    try:
        if args.command == "provision":
            provision()
            return
        store.initialize()
        if args.command == "server":
            result = control_server(args.action)
        elif args.command == "model":
            if args.action in {"stop", "restart"}:
                manager.stop()
            result = manager.start() if args.action in {"start", "restart"} else {"state": "stopped"}
        elif args.command == "status":
            result = {"manager_running": bool(manager.identity(settings.run / "manager.json")), "model": manager.status()}
        else:
            result = manager.run_download(verify_only=args.command == "verify")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
