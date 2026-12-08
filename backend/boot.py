"""有限的开机入口；只使用已下载并校验的模型，不自动下载或抢占资源。"""

import time
import httpx
from . import manager, store, download
from .cli import control_server
from .settings import settings


def console_ready():
    """读取真实网关健康；网络地址尚未就绪时返回False，不启动模型。"""
    host = settings.host if settings.host != "0.0.0.0" else "127.0.0.1"
    try:
        return httpx.get(f"http://{host}:{settings.port}/health", timeout=2, trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


def main():
    """启动控制台；配置允许时最多等待驱动/资源两分钟，再尝试加载一次模型。"""
    store.initialize()
    # 探测耗时也计入总期限，为单次探测和systemd的180秒超时保留余量。
    deadline = time.monotonic() + 120
    ready = False
    while time.monotonic() < deadline - 6:
        try:
            control_server("start")
            if console_ready():
                ready = True
                break
        except ValueError:
            pass
        time.sleep(min(5, max(0, deadline - time.monotonic() - 6)))
    if not ready:
        raise RuntimeError("开机管理台未在120秒内就绪，请检查监听地址和凭据")
    config = store.get_config()
    if not config or not config.auto_start:
        return
    if not download.verified():
        store.event("autostart", "开机未自动加载：权重尚未校验，管理台仍可使用")
        return
    error = ""
    while time.monotonic() < deadline - 6:
        try:
            manager.start()
            store.event("autostart", "已提交开机模型加载，真实就绪状态以健康检查为准")
            return
        except ValueError as failure:
            error = str(failure)
            time.sleep(min(5, max(0, deadline - time.monotonic() - 6)))
    store.event("error", f"开机资源检查未通过，未强制加载：{error}")


if __name__ == "__main__":
    main()
