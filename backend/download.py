"""固定清单下载与 SHA256 校验；真实权重仅存储在模型根目录内。"""

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from .settings import PROJECT, settings


def manifest():
    """读取项目锁定的上游文件清单；不接受客户端指定仓库。"""
    return json.loads((PROJECT / "docs/model-manifest.json").read_text(encoding="utf-8"))


def file_status():
    """统计所需模型文件的大小；大小相符不等于哈希已验证。"""
    items = []
    for item in manifest()["files"]:
        path = settings.model_path("qwen4/" + item["path"])
        actual = path.stat().st_size if path.is_file() else 0
        items.append({**item, "actual_size": actual, "complete_size": actual == item["size"]})
    return items


def verify():
    """逐文件检查 GGUF 魔数、长度和 SHA256；任意错误立即失败。"""
    for item in file_status():
        path = settings.model_path("qwen4/" + item["path"])
        if not item["complete_size"]:
            raise ValueError(f"文件未完成：{item['path']}")
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            if handle.read(4) != b"GGUF":
                raise ValueError(f"不是 GGUF 权重：{item['path']}")
            handle.seek(0)
            while chunk := handle.read(8 * 2**20):
                digest.update(chunk)
        if digest.hexdigest() != item["sha256"]:
            raise ValueError(f"SHA256 不匹配：{item['path']}；保留文件供排查，不自动删除")
        print(f"SHA256 OK {item['path']}", flush=True)
    marker = {"revision": manifest()["revision"], "files": [file_identity(i) for i in manifest()["files"]]}
    (settings.data / "verification.json").write_text(json.dumps(marker), encoding="utf-8")
    return marker


def file_identity(item):
    """记录大小、修改时间和 inode，使更换权重后旧校验失效。"""
    path = settings.model_path("qwen4/" + item["path"])
    info = path.stat()
    return {"path": item["path"], "size": info.st_size, "mtime_ns": info.st_mtime_ns, "inode": info.st_ino}


def verified():
    """只认可当前固定 revision 且文件身份未改变的校验结果。"""
    try:
        old = json.loads((settings.data / "verification.json").read_text())
        return old == {"revision": manifest()["revision"], "files": [file_identity(i) for i in manifest()["files"]]}
    except (OSError, ValueError):
        return False


def download():
    """使用官方 HF 客户端断点缓存下载固定文件；下载后做完整校验。"""
    from huggingface_hub import hf_hub_download
    spec = manifest()
    items = file_status()
    missing = sum(max(0, i["size"] - i["actual_size"]) for i in items)
    if shutil.disk_usage(settings.models).free < missing * 1.1 + 5 * 2**30:
        raise ValueError("磁盘不足：需下载剩余体积的 110% 并额外保留 5 GiB")
    root = settings.models / "qwen4"
    root.mkdir(exist_ok=True)
    print(f"repo={spec['repo']} revision={spec['revision']} endpoint={os.getenv('HF_ENDPOINT', 'https://huggingface.co')}", flush=True)
    for item in items:
        if item["complete_size"]:
            print(f"大小已完整，稍后校验：{item['path']}", flush=True)
            continue
        hf_hub_download(repo_id=spec["repo"], filename=item["path"], revision=spec["revision"], local_dir=root,
                        endpoint=os.getenv("HF_ENDPOINT", "https://huggingface.co"), token=os.getenv("HF_TOKEN") or None)
    verify()


if __name__ == "__main__":
    try:
        verify() if "--verify" in sys.argv else download()
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr, flush=True)
        sys.exit(1)
