"""下载与校验生成模型。清单固定在仓库，权重留在本机模型目录。"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.parse import quote

from .settings import PROJECT, settings

GIB = 2**30


@lru_cache(maxsize=1)
def manifests():
    """按用途读取版本和摘要清单，调用方只使用 image 或 video。"""
    entries = json.loads((PROJECT / "docs/generation-manifest.json").read_text(encoding="utf-8"))
    return {entry["id"]: entry for entry in entries}


def model_root(kind):
    """解析本机指定用途的权重目录，禁止任意仓库和外部路径。"""
    if kind not in manifests():
        raise ValueError("未知的生成模型")
    return settings.model_path(f"generation/{kind}")


def _file(kind, name):
    """将清单条目限制在对应模型目录下。"""
    root = model_root(kind)
    path = (root / name).resolve()
    if path == root or not path.is_relative_to(root):
        raise ValueError(f"无效模型文件：{name}")
    return path


def _identity(kind, item):
    """记录文件身份，替换、修改或截断后需要重新验证。"""
    st = _file(kind, item["path"]).stat()
    return [item["path"], st.st_size, st.st_ino, st.st_mtime_ns, st.st_ctime_ns]


def verified(kind):
    """只接受匹配当前版本及全部文件身份的完整校验记录。"""
    spec = manifests()[kind]
    try:
        marker = json.loads((model_root(kind) / ".verified.json").read_text(encoding="utf-8"))
        return marker == {
            "revision": spec["revision"],
            "files": [_identity(kind, item) for item in spec["files"]],
        }
    except (OSError, ValueError):
        return False


def progress(kind):
    """根据完整文件和 Hugging Face 断点文件返回真实下载字节数。"""
    spec = manifests()[kind]
    root = model_root(kind)
    total = sum(item["size"] for item in spec["files"])
    complete = sum(_size(_file(kind, item["path"])) for item in spec["files"])
    partial = sum(_size(path) for path in (root / ".cache/huggingface/download").rglob("*.incomplete"))
    for item in spec["files"]:
        try:
            info = (root / ".parallel" / item["path"]).stat()
            partial += min(info.st_size, getattr(info, "st_blocks", 0) * 512)
        except FileNotFoundError:
            pass
    return {"repo": spec["repo"], "revision": spec["revision"], "total_bytes": total,
            "downloaded_bytes": min(total, complete + partial), "verified": verified(kind),
            "downloading": _downloading(kind)}


def _downloading(kind):
    """检查可信下载进程是否持有项目锁；断点文件不代表仍在下载。"""
    if os.name != "posix":
        return False
    import fcntl

    try:
        with (settings.run / f"generation-assets-{kind}.lock").open("r") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


def _size(path):
    """下载文件可能在统计期间完成并被移动，缺失时记为零。"""
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def verify(kind):
    """权重比较 SHA256，配置和分词器比较上游 Git blob；全部成功才提交标记。"""
    spec = manifests()[kind]
    identities = []
    for item in spec["files"]:
        name = item["path"]
        identity = _identity(kind, item)
        if identity[1] != item["size"]:
            raise ValueError(f"文件大小不匹配：{name}")
        if "sha256" in item:
            digest, expected = hashlib.sha256(), item["sha256"]
        else:
            digest, expected = hashlib.sha1(), item["git_blob"]
            digest.update(f"blob {item['size']}\0".encode())
        with _file(kind, name).open("rb") as handle:
            while block := handle.read(8 * 2**20):
                digest.update(block)
        if digest.hexdigest() != expected or identity != _identity(kind, item):
            raise ValueError(f"文件摘要不匹配或校验期间被替换：{name}")
        identities.append(identity)
        print(f"{kind}: 校验通过 {name}", flush=True)
    marker = model_root(kind) / ".verified.json"
    temp = marker.with_suffix(".tmp")
    temp.write_text(json.dumps({"revision": spec["revision"], "files": identities}), encoding="utf-8")
    temp.replace(marker)


def _download_file(kind, item):
    """使用官方客户端继续文件断点，失败时保留已下载内容。"""
    from huggingface_hub import hf_hub_download

    name = item["path"]
    if _size(_file(kind, name)) == item["size"]:
        return
    spec = manifests()[kind]
    for attempt in range(3):
        try:
            hf_hub_download(repo_id=spec["repo"], filename=name, revision=spec["revision"],
                            local_dir=model_root(kind), endpoint="https://huggingface.co",
                            token=False)
            print(f"{kind}: 下载完成 {name}", flush=True)
            return
        except Exception as error:
            if attempt == 2:
                raise
            print(f"{kind}: 重试 {name} ({type(error).__name__})", flush=True)
            time.sleep(3 * (attempt + 1))


def _download_mirror(kind, limit_mib):
    """仅并行下载已确认相同的镜像文件，恢复 HF 前缀或 aria2 自身断点。"""
    root = model_root(kind)
    spec = manifests()[kind]
    tools = PROJECT / "runtime/download-tools"
    aria = tools / "usr/bin/aria2c"
    if not aria.is_file():
        raise ValueError("缺少项目内的 aria2c；可直接运行官方 Hugging Face 下载")
    entries = []
    for item in spec["files"]:
        name = item["path"]
        if not item.get("mirror") or _size(_file(kind, name)) == item["size"]:
            continue
        staging = root / ".parallel" / name
        staging.parent.mkdir(parents=True, exist_ok=True)
        if not staging.exists():
            cache = root / ".cache/huggingface/download" / staging.relative_to(root / ".parallel").parent
            prefixes = list(cache.glob(f"*.{item['sha256']}.incomplete"))
            if len(prefixes) == 1 and 0 < _size(prefixes[0]) < item["size"]:
                prefixes[0].replace(staging)
        url = f"https://www.modelscope.cn/models/{spec['repo']}/resolve/master/{quote(name)}"
        entries.append((item, staging, url))
    if not entries:
        return
    workers, connections = (2, 4) if limit_mib <= 4 else (4, 10)
    with tempfile.NamedTemporaryFile("w", dir=settings.run, encoding="utf-8") as listing:
        for item, staging, url in entries:
            listing.write(f"{url}\n  dir={staging.parent}\n  out={staging.name}\n  checksum=sha-256={item['sha256']}\n")
        listing.flush()
        env = {**os.environ, "LD_LIBRARY_PATH": str(tools / "usr/lib/x86_64-linux-gnu")}
        subprocess.run([
            str(aria), "--no-conf=true", "--continue=true", "--check-integrity=true",
            "--file-allocation=none", "--auto-file-renaming=false", "--max-tries=8", "--retry-wait=3",
            "--timeout=45", "--connect-timeout=12", "--summary-interval=30", "--download-result=hide",
            f"--max-concurrent-downloads={workers}", f"--split={connections}",
            f"--max-connection-per-server={connections}", "--min-split-size=32M",
            "--auto-save-interval=5", f"--max-overall-download-limit={limit_mib}M",
            f"--input-file={listing.name}",
        ], env=env, check=True)
    for item, staging, _ in entries:
        target = _file(kind, item["path"])
        if _size(staging) != item["size"] or staging.with_name(staging.name + ".aria2").exists():
            raise ValueError(f"镜像文件未完整下载：{item['path']}")
        target.parent.mkdir(parents=True, exist_ok=True)
        staging.replace(target)


def download(kinds, mirror=False, limit_mib=35):
    """同一个模型仅允许一个下载命令，多个模型可以分别续传。"""
    import fcntl

    needed = sum(p["total_bytes"] - p["downloaded_bytes"] for p in map(progress, manifests()))
    if shutil.disk_usage(settings.models).free < needed + 20 * GIB:
        raise ValueError("磁盘余量不足，需容纳生成权重并留出 20 GiB")
    for kind in kinds:
        with (settings.run / f"generation-assets-{kind}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if verified(kind):
                print(f"{kind}: 已校验，跳过", flush=True)
                continue
            items = sorted(manifests()[kind]["files"], key=lambda item: -item["size"])
            print(f"{kind}: {manifests()[kind]['repo']} @ {manifests()[kind]['revision']}", flush=True)
            if mirror:
                print(f"{kind}: 镜像下载限速 {limit_mib} MiB/s", flush=True)
                _download_mirror(kind, limit_mib)
            with ThreadPoolExecutor(max_workers=5) as pool:
                for _ in pool.map(lambda item: _download_file(kind, item), items):
                    pass
            verify(kind)


def main():
    """允许服务器管理员恢复指定模型下载或直接检验本地文件。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=("image", "video", "all"), default="all", nargs="?")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--mirror", action="store_true", help="使用已核对上游 SHA256 的 ModelScope 镜像")
    parser.add_argument("--limit-mib", type=int, default=35, help="镜像权重下载总限速 MiB/s（1–35）")
    args = parser.parse_args()
    if not 1 <= args.limit_mib <= 35:
        parser.error("--limit-mib 必须在 1 到 35 之间")
    kinds = ("image", "video") if args.model == "all" else (args.model,)
    if args.verify:
        for kind in kinds:
            verify(kind)
    else:
        download(kinds, mirror=args.mirror, limit_mib=args.limit_mib)


if __name__ == "__main__":
    main()
