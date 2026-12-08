"""读取真实资源并给出保守预算；预算不是实测峰值或性能承诺。"""

import platform
import re
import shutil
import socket
import subprocess
import psutil
from .settings import settings


def gpu_metrics():
    """读取 NVIDIA 驱动指标；无驱动或超时返回空列表。"""
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=index,name,memory.total,memory.free,utilization.gpu", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=4, check=True)
        return [{"index": int(v[0]), "name": v[1].strip(), "total": int(v[2]) * 2**20, "free": int(v[3]) * 2**20, "utilization": int(v[4])} for line in result.stdout.splitlines() if len(v := line.split(",")) == 5]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def gpu_uuid(index: int) -> str:
    """将 nvidia-smi 的物理卡编号转换为 CUDA 可见设备 UUID。"""
    result = subprocess.check_output([
        "nvidia-smi", "-i", str(index), "--query-gpu=uuid", "--format=csv,noheader",
    ], text=True, timeout=4).strip()
    if not re.fullmatch(r"GPU-[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}", result):
        raise ValueError(f"无法确认 GPU {index} 的物理设备身份")
    return result


def snapshot():
    """采集内存、交换、磁盘、CPU 与显卡；系统未提供的字段为 None。"""
    memory = psutil.virtual_memory()
    swap = psutil.swap_memory()
    disk = shutil.disk_usage(settings.models)
    return {"hostname": socket.gethostname(), "os": platform.platform(), "cpu_count": psutil.cpu_count(),
            "cpu_percent": psutil.cpu_percent(), "memory": {"total": memory.total, "available": memory.available, "used": memory.used,
            "free": memory.free, "active": getattr(memory, "active", None), "wired": getattr(memory, "wired", None),
            "swap_used": swap.used, "swap_total": swap.total}, "disk": {"total": disk.total, "free": disk.free},
            "gpus": gpu_metrics()}


def cache_bytes():
    """统计本项目专属磁盘推理缓存，不把共享缓存或下载权重计入。"""
    cache = settings.data / "inference-cache"
    if cache.is_symlink() or not cache.resolve().is_relative_to(settings.data):
        return None
    try:
        return sum(p.stat().st_size for p in cache.rglob("*") if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(cache.resolve()))
    except OSError:
        return None


def port_available(port: int, host="127.0.0.1"):
    """通过实际绑定检查本机端口；返回结果不替代后端自身绑定检查。"""
    try:
        with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as sock:
            # Linux服务使用SO_REUSEADDR；否则已停止服务的TIME_WAIT会被误报为占用。
            if platform.system() == "Linux":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
        return True
    except OSError:
        return False


def memory_budget(config, weight_bytes: int, metrics=None):
    """按完整权重、BF16 KV 上界及缓冲保守估算，返回拒绝启动的具体原因。"""
    metrics = metrics or snapshot()
    # 10 个全注意力层，K/V 各 2 头、每头 256 维、BF16；不依赖稀疏压缩节约。
    kv = config.context_length * 10 * 2 * 2 * 256 * 2
    recurrent = 512 * 2**20
    runtime = 2 * 2**30 + recurrent + (2**30 if config.enable_mtp else 0)
    cpu_required = weight_bytes + kv + runtime + settings.reserve
    gpu_required = 0
    placement = "完整权重驻留 CPU"
    if config.gpu_layers == 99:
        from .download import manifest
        files = manifest()["files"]
        ple = next(i["size"] for i in files if "00002-of-00002" in i["path"])
        # 固定此版本第二分片是 PLE；显式 -ot + mmap/lazy 只将 PLE 留在主机。
        cpu_required = ple + 2 * 2**30 + runtime + settings.reserve
        gpu_required = weight_bytes - ple + kv + runtime + settings.gpu_reserve
        placement = "PLE 完整映射 CPU；其余权重 GPU；额外 2 GiB 主机加载缓冲"
    reasons = []
    if metrics["memory"]["available"] < cpu_required:
        reasons.append(f"可用内存 {metrics['memory']['available']/2**30:.1f} GiB，小于保守预算 {cpu_required/2**30:.1f} GiB（含系统保留）")
    if config.gpu_layers:
        gpu = next((g for g in metrics["gpus"] if g["index"] == config.gpu_device), None)
        if not gpu_required:
            gpu_required = weight_bytes + kv + runtime + settings.gpu_reserve
        if not gpu:
            reasons.append("指定 GPU 不存在或无法读取显存")
        elif gpu["free"] < gpu_required:
            reasons.append(f"GPU {config.gpu_device} 空闲显存 {gpu['free']/2**30:.1f} GiB，小于保守上界 {gpu_required/2**30:.1f} GiB；需安排独立资源")
    return {"allowed": not reasons, "reasons": reasons, "weights": weight_bytes, "kv_cache": kv,
            "runtime": runtime, "system_reserve": settings.reserve, "cpu_required": cpu_required,
            "gpu_required": gpu_required, "estimated": True, "method": placement + " + BF16 KV 上界；分配峰值仍需启动验证"}
