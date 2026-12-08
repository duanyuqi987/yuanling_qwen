"""固定内部任务 worker；将子进程输出轮转写盘并记录真实退出码。"""

import json
import logging
from logging.handlers import RotatingFileHandler
import signal
import subprocess
import sys
import time
from pathlib import Path


def main():
    """读取仅由服务端生成的任务文件；转发进程组信号并完整记录结果。"""
    import os
    job = Path(sys.argv[1])
    spec = json.loads(job.read_text())
    logger = logging.getLogger("worker")
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(spec["log"], maxBytes=10 * 2**20, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    process = None

    def terminate(_signum, _frame):
        """同组子进程已收到 TERM；worker 保持存活以回收并记录退出。"""
        if process and process.poll() is None:
            process.terminate()

    signal.signal(signal.SIGTERM, terminate)
    parent_pid = os.getpid()

    def parent_death_signal():
        """Linux 子进程随 worker 死亡收到 TERM；同时处理 fork/prctl 间竞态。"""
        import ctypes
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        if ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM) != 0:
            os._exit(127)
        if os.getppid() != parent_pid:
            os._exit(127)

    try:
        process = subprocess.Popen(spec["command"], env={**os.environ, **spec["env"]}, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   preexec_fn=parent_death_signal if sys.platform == "linux" else None)
        import psutil
        p = psutil.Process(process.pid)
        job.with_suffix(".child.json").write_text(json.dumps({"pid": p.pid, "created": p.create_time(), "cmdline": p.cmdline()}))
        for line in iter(process.stdout.readline, b""):
            logger.info(line.decode("utf-8", errors="replace").rstrip()[:16384])
        code = process.wait()
    except Exception as error:
        logger.exception("启动失败：%s", error)
        code = 1
    result = {"code": code, "at": time.time()}
    job.with_suffix(".result.json").write_text(json.dumps(result))
    logger.info("任务结束 code=%s", code)
    return code


if __name__ == "__main__":
    sys.exit(main())
