"""受控进程生命周期：跨 CLI/API 加锁，按 PID、创建时间和命令核对身份。"""

import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
import httpx
import psutil
from . import download, store
from .resources import cache_bytes, gpu_uuid, memory_budget, port_available
from .settings import PROJECT, settings


@contextmanager
def operation_lock():
    """Linux 跨进程排他锁；生产脚本和管理 API 共用同一把锁。"""
    import fcntl
    with (settings.run / "operation.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def identity(path: Path):
    """仅返回与记录完全匹配的活进程，拒绝 PID 重用后的其他进程。"""
    try:
        saved = json.loads(path.read_text())
        process = psutil.Process(saved["pid"])
        if process.status() == psutil.STATUS_ZOMBIE or abs(process.create_time() - saved["created"]) > 0.01:
            return None
        if process.cmdline() != saved["cmdline"]:
            return None
        if process.uids().real != os.getuid():
            return None
        return process
    except (OSError, ValueError, KeyError, psutil.Error):
        return None


def record_process(path: Path, process: subprocess.Popen, extra=None):
    """原子记录进程身份；任何密钥都通过环境传递，不进入命令行。"""
    p = psutil.Process(process.pid)
    value = {"pid": p.pid, "created": p.create_time(), "cmdline": p.cmdline(), **(extra or {})}
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value), encoding="utf-8")
    os.chmod(temp, 0o600)
    temp.replace(path)


def active(kind):
    """把已核对的worker或残留真实子进程都视作活动任务，防止并发覆盖。"""
    return identity(settings.run / f"{kind}.json") or identity(settings.run / f"{kind}-job.child.json")


def rotate_log(name):
    """每次启动前保留一份旧日志；进程运行日志由 worker 限制体积。"""
    path = settings.logs / name
    if path.exists() and path.stat().st_size > 10 * 2**20:
        path.replace(path.with_suffix(".log.1"))
    return path


def launch_worker(kind: str, command: list[str], env=None, extra=None):
    """通过固定 worker 记录有限日志；参数数组启动，绝不启用 shell。"""
    path = settings.run / f"{kind}.json"
    job = settings.run / f"{kind}-job.json"
    public_env = {k: v for k, v in (env or {}).items() if k != "LLAMA_API_KEY"}
    job.write_text(json.dumps({"command": command, "log": str(rotate_log(f"{kind}.log")), "env": public_env}), encoding="utf-8")
    os.chmod(job, 0o600)
    with open(os.devnull, "wb") as sink:
        process = subprocess.Popen([sys.executable, "-m", "backend.worker", str(job)], cwd=PROJECT,
                                   env={**os.environ, **(env or {})}, stdin=subprocess.DEVNULL, stdout=sink, stderr=sink, start_new_session=True)
    record_process(path, process, extra)
    return process.pid


def job_state(kind):
    """返回下载/校验的状态及真实退出码。"""
    path = settings.run / f"{kind}.json"
    if identity(path):
        progress = None
        if kind == "download":
            try:
                record = json.loads(path.read_text())
                token = record.get("relay_job")
                candidate = json.loads((settings.run / (f"relay-{token}.json" if token else "relay-progress.json")).read_text())
                if candidate.get("revision") == download.manifest()["revision"] and time.time() - candidate["heartbeat"] < 90:
                    progress = {k: candidate[k] for k in ("bytes", "total", "file") if k in candidate}
            except (OSError, ValueError, KeyError):
                pass
        return {"state": "running", "progress": progress}
    try:
        result = json.loads((settings.run / f"{kind}-job.result.json").read_text())
        return {"state": "complete" if result["code"] == 0 else "failed", **result}
    except (OSError, ValueError):
        return {"state": "idle"}


def run_download(verify_only=False):
    """幂等启动下载或校验任务，不与运行中推理同时修改权重。"""
    with operation_lock():
        if active("model"):
            raise ValueError("请先停止推理服务，再下载或校验权重")
        if identity(settings.run / "download.json"):
            return {"state": "running"}
        if active("download"):
            raise ValueError("下载子进程尚未退出，请先取消残留任务")
        result = settings.run / "download-job.result.json"
        result.unlink(missing_ok=True)
        command = [sys.executable, "-m", "backend.download"] + (["--verify"] if verify_only else [])
        pid = launch_worker("download", command)
        store.event("verify" if verify_only else "download", "开始完整校验" if verify_only else "开始固定版本下载")
        return {"state": "running", "pid": pid}


def begin_relay():
    """锁内启动唯一中继任务；检查模型互斥和磁盘，绝不抢占已有任务。"""
    with operation_lock():
        if identity(settings.run / "model.json") or identity(settings.run / "model-job.child.json"):
            raise ValueError("推理仍在运行，请先停止再中继下载")
        if identity(settings.run / "download.json") or identity(settings.run / "download-job.child.json"):
            raise ValueError("已有下载、校验或中继任务；请等待完成或显式取消")
        total = sum(i["size"] for i in download.manifest()["files"])
        # 不依赖稀疏文件逻辑大小扣减；保守为全部目标文件另留空间。
        if shutil.disk_usage(settings.models).free < total * 1.1 + 5 * 2**30:
            raise ValueError("磁盘不足：中继需完整目标体积110%并额外保留5GiB")
        token = secrets.token_hex(16)
        progress = settings.run / f"relay-{token}.json"
        progress.write_text(json.dumps({"token": token, "revision": download.manifest()["revision"], "heartbeat": time.time(), "bytes": 0, "total": total, "file": "", "complete": False}))
        (settings.run / f"relay-{token}.lease").write_text(str(time.time()))
        (settings.run / "download-job.result.json").unlink(missing_ok=True)
        launch_worker("download", [sys.executable, "-m", "backend.relay_guard", token], extra={"relay_job": token})
        store.event("relay", "本机中继下载已启动，使用独立任务身份")
        return {"token": token}


def start(context_trial=False):
    """验证权重、端口和资源后启动固定 llama-server；重复调用返回当前状态。"""
    with operation_lock():
        if identity(settings.run / "model.json"):
            return {"state": "already_started"}
        if active("model"):
            raise ValueError("存在残留模型子进程，请先执行停止")
        config = store.get_config()
        if not config:
            raise ValueError("尚未登记模型")
        if config.gpu_layers and active("generation"):
            try:
                record = settings.run / "generation.json"
                if not identity(record):
                    raise ValueError("只剩生成子进程")
                leased_gpu = json.loads(record.read_text())["gpu"]
            except (OSError, ValueError, KeyError) as error:
                raise ValueError("生成任务显卡身份未确认，请等待任务退出后重试") from error
            if config.gpu_device == leased_gpu:
                raise ValueError(f"GPU {leased_gpu} 正在执行生成任务，请等待或选择其他显卡")
        if active("generation"):
            raise ValueError("生成进程正在使用主机内存，请等待任务结束后再冷启动 Qwen4")
        if identity(settings.run / "download.json"):
            raise ValueError("下载/校验正在进行")
        if not download.verified():
            raise ValueError("模型尚未完成 SHA256 校验，请先下载并校验")
        model = settings.model_path(config.model_path)
        expected_model = settings.model_path("qwen4/" + download.manifest()["files"][0]["path"])
        if model != expected_model:
            raise ValueError("模型路径不属于当前固定版本校验清单，拒绝以 Qwen4 名称加载其他权重")
        if not model.is_file() or not settings.llama.is_file():
            raise ValueError("模型文件或 llama-server 不存在，请完成安装")
        if not port_available(config.port) or config.port == settings.port:
            raise ValueError(f"端口 {config.port} 已占用，未启动任何实例")
        if config.max_output >= config.context_length:
            raise ValueError("最大输出长度必须小于当前上下文")
        if config.context_length > 32768 and not store.validations().get(f"context:{config.context_length}") and not context_trial:
            raise ValueError("大上下文尚未验证；需显式选择上下文启动试验")
        weights = sum(i["size"] for i in download.manifest()["files"])
        budget = memory_budget(config, weights)
        if not budget["allowed"]:
            raise ValueError("；".join(budget["reasons"]))
        try:
            visible = gpu_uuid(config.gpu_device) if config.gpu_layers else ""
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError(f"无法查询 GPU {config.gpu_device} 的物理设备身份") from error
        command = [str(settings.llama), "--model", str(model), "--alias", config.model_id, "--host", "127.0.0.1",
                   "--port", str(config.port), "--ctx-size", str(config.context_length), "--n-predict", str(config.max_output),
                   "--batch-size", str(config.batch_size), "--ubatch-size", str(min(256, config.batch_size)),
                   "--parallel", "1", "--threads", str(config.threads), "--threads-batch", str(config.threads),
                   "--n-gpu-layers", str(config.gpu_layers), "--jinja", "--metrics", "--no-webui",
                   "--load-mode", "mmap", "--lazy-mode", "on", "--override-tensor", "per_layer_token_embd=CPU", "--min-p", "0.0",
                   "--temp", str(config.temperature), "--top-p", str(config.top_p), "--top-k", str(config.top_k),
                   "--presence-penalty", str(config.presence_penalty), "--cache-type-k", "f16", "--cache-type-v", "f16"]
        if config.enable_vision:
            command += ["--mmproj", str(settings.model_path("qwen4/mmproj-F16.gguf"))]
        if config.enable_mtp:
            command += ["--spec-type", "draft-mtp", "--spec-draft-n-max", "2"]
        cache = settings.data / "inference-cache"
        if cache.is_symlink() or not cache.resolve().is_relative_to(settings.data):
            raise ValueError("推理缓存目录超出本项目数据目录")
        cache.mkdir(exist_ok=True)
        (settings.run / "model-job.result.json").unlink(missing_ok=True)
        pid = launch_worker("model", command, {"CUDA_VISIBLE_DEVICES": visible, "LLAMA_API_KEY": settings.api_key, "CUDA_CACHE_PATH": str(cache), "CUDA_CACHE_MAXSIZE": "268435456"},
                            {"port": config.port, "context": config.context_length, "trial": context_trial})
        store.event("start", f"推理启动中，PID {pid}，上下文 {config.context_length}")
        return {"state": "starting", "pid": pid, "budget": budget}


def _group_children(process):
    """筛选和已确认进程同组的后代，保留独立会话中的其他受管服务。"""
    group = os.getpgid(process.pid)
    members = []
    for child in process.children(recursive=True):
        try:
            if os.getpgid(child.pid) == group:
                members.append(child)
        except ProcessLookupError:
            pass
    return members


def terminate_record(path: Path):
    """仅终止已核对身份的进程组；等待退出，超时再终止该组的残留进程。"""
    process = identity(path)
    if not process:
        # worker 异常死亡时，仍只能按保存的真实子进程身份恢复停止。
        child = identity(path.with_name(path.stem + "-job.child.json"))
        if child:
            children = _group_children(child)
            child.terminate()
            for p in children:
                p.terminate()
            _, alive = psutil.wait_procs([child, *children], timeout=20)
            for p in alive:
                p.kill()
            if psutil.wait_procs(alive, timeout=5)[1]:
                raise ValueError("残留子进程未退出")
            path.unlink(missing_ok=True)
            return True
        path.unlink(missing_ok=True)
        return False
    pid = process.pid
    if os.getpgid(pid) != pid:
        raise ValueError("进程组身份不符，拒绝发送信号")
    members = [process, *_group_children(process)]
    os.killpg(pid, signal.SIGTERM)
    _, alive = psutil.wait_procs(members, timeout=20)
    for member in alive:
        try:
            member.kill()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(alive, timeout=5)
    if alive:
        raise ValueError("停止超时，仍有本项目进程未退出")
    path.unlink(missing_ok=True)
    return True


def stop():
    """幂等停止本项目推理进程，不影响网关、下载或其他用户的进程。"""
    with operation_lock():
        marker = settings.run / "model.stopping"
        marker.write_text(str(time.time()))
        try:
            changed = terminate_record(settings.run / "model.json")
            (settings.run / "model-job.result.json").unlink(missing_ok=True)
            store.event("stop", "推理服务已停止" if changed else "推理服务已经停止")
            return {"state": "stopped"}
        finally:
            marker.unlink(missing_ok=True)


def status():
    """结合进程身份与真实后端健康检查报告状态；崩溃时读取 worker 退出码。"""
    config = store.get_config()
    process = identity(settings.run / "model.json")
    state, error, rss, uptime = "not_installed", None, None, None
    ready = False
    if config:
        if all(i["complete_size"] for i in download.file_status()):
            state = "downloaded"
        if process:
            state = "starting"
            try:
                rss = sum(p.memory_info().rss for p in [process, *process.children(recursive=True)] if p.is_running())
                uptime = time.time() - process.create_time()
                response = httpx.get(f"http://127.0.0.1:{config.port}/health", timeout=1, headers={"Authorization": f"Bearer {settings.api_key}"}, trust_env=False)
                ready = response.status_code == 200
                if ready:
                    state = "running"
                    record = json.loads((settings.run / "model.json").read_text())
                    if record.get("trial") and f"context:{record['context']}" not in store.validations():
                        store.validate_capability(f"context:{record['context']}", {"health": 200, "pid": process.pid})
            except (OSError, ValueError, psutil.Error, httpx.HTTPError):
                pass
        elif (result := job_state("model")).get("state") == "failed":
            state = "failed"
            error = f"推理进程退出，code={result.get('code')}；-9/137 可能是 OOM，需结合日志确认"
        elif (settings.run / "model.json").exists():
            state = "failed"
            error = "推理 worker 异常退出，缺少正常结束记录；请查看日志并执行停止回收残留进程"
    job = job_state("download")
    if job.get("state") == "failed" and not error:
        error = f"下载或校验任务失败，code={job.get('code')}；请查看下载日志，断点已保留"
    marker = settings.run / "model.stopping"
    try:
        if time.time() - marker.stat().st_mtime < 30 and active("model"):
            state = "stopping"
    except OSError:
        pass
    return {"state": state, "ready": ready, "error": error, "process_memory": rss, "uptime": uptime,
            "cache_bytes": cache_bytes(), "verified": download.verified(), "download": job, "config": config.model_dump() if config else None}
