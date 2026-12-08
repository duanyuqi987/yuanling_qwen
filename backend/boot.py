"""有限的开机入口；只使用已下载并校验的模型，不自动下载或抢占资源。"""

import time
from . import manager, store, download
from .cli import control_server


def main():
    """启动控制台；配置允许时最多等待驱动/资源两分钟，再尝试加载一次模型。"""
    store.initialize()
    control_server("start")
    config = store.get_config()
    if not config or not config.auto_start:
        return
    if not download.verified():
        store.event("autostart", "开机未自动加载：权重尚未校验，管理台仍可使用")
        return
    error = ""
    for _ in range(24):
        try:
            manager.start()
            store.event("autostart", "已提交开机模型加载，真实就绪状态以健康检查为准")
            return
        except ValueError as failure:
            error = str(failure)
            time.sleep(5)
    store.event("error", f"开机资源检查未通过，未强制加载：{error}")


if __name__ == "__main__":
    main()
