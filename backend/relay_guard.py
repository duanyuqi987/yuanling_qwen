"""本机中继下载的远程看守；超时退出，完成后在服务器完整校验。"""

import json
import time
import sys
import shutil
from . import download
from .settings import settings


def main():
    """仅观察固定进度文件，永不执行客户端命令；断连 90 秒后退出。"""
    token = sys.argv[1] if len(sys.argv) > 1 else None
    if token and (len(token) != 32 or not all(c in "0123456789abcdef" for c in token)):
        raise ValueError("中继任务身份无效")
    # 无token分支只兼容本次已运行的旧任务；新任务使用独立进度文件。
    progress = settings.run / (f"relay-{token}.json" if token else "relay-progress.json")
    started = time.time()
    previous = None
    while True:
        try:
            state = json.loads(progress.read_text())
            if token and state.get("token") != token:
                raise ValueError("中继任务身份不匹配")
            if shutil.disk_usage(settings.models).free < 5 * 2**30:
                raise RuntimeError("磁盘已触及5GiB保留，终止中继；分块保留")
            if token:
                (settings.run / f"relay-{token}.lease").write_text(str(time.time()))
            if state.get("revision") != download.manifest()["revision"]:
                raise ValueError("中继版本与固定清单不符")
            if time.time() - state["heartbeat"] > 90:
                raise TimeoutError("本机中继心跳超时；断点保留，请重试中继或官方下载")
            value = (state.get("bytes"), state.get("file"))
            if value != previous:
                print(f"中继下载 {state.get('file')} 已完成分块 {state.get('bytes', 0)/2**30:.2f} GiB / {state.get('total', 0)/2**30:.2f} GiB", flush=True)
                previous = value
            if state.get("complete"):
                download.verify()
                return
            if state.get("error"):
                raise RuntimeError(state["error"])
        except FileNotFoundError:
            if time.time() - started > 20:
                raise TimeoutError("未收到中继心跳")
        time.sleep(3)


if __name__ == "__main__":
    main()
