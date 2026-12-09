"""管理台专属生成任务：固定模型、SQLite 队列、一次一个 GPU 进程。"""

import asyncio
import base64
import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import psutil
from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import generation_assets, manager, store
from .resources import gpu_metrics, gpu_uuid
from .settings import PROJECT, settings

GIB = 2**30
INPUT_LIMIT = 8 * 2**20
MAX_QUEUED = 8
IMAGE_SIZES = ("512x512", "1024x1024", "1024x576", "576x1024")
HD_VIDEO_SIZES = ("1280x704", "704x1280", "1280x720")
VIDEO_SIZES = ("640x384", "384x640", *HD_VIDEO_SIZES)
VIDEO_FRAMES = (17, 49, 121)
RUNTIME = PROJECT / "runtime/generation-venv"
LOGGER = logging.getLogger(__name__)
router = APIRouter()


class GenerationRequest(BaseModel):
    """生成只接收提示词、固定预设和可选的内联图片或站内作品。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mode: Literal["text_to_image", "text_to_video", "image_to_video"]
    prompt: str = Field(min_length=1, max_length=2000)
    size: str | None = None
    frames: int | None = None
    seed: int | None = Field(default=None, ge=0, le=2**32 - 1)
    source_job: UUID | None = None
    image: str | None = Field(default=None, max_length=(4 * (INPUT_LIMIT + 2) // 3) + 100)

    @model_validator(mode="after")
    def check_preset(self):
        """根据模式绑定合法分辨率、视频帧数及参考图来源。"""
        image_output = self.mode == "text_to_image"
        self.size = self.size or ("1024x1024" if image_output else "640x384")
        if self.size not in (IMAGE_SIZES if image_output else VIDEO_SIZES):
            raise ValueError("尺寸不在当前模式的预设列表")
        if image_output and self.frames is not None:
            raise ValueError("图片任务不接受视频帧数")
        if not image_output:
            self.frames = 49 if self.frames is None else self.frames
            if self.frames not in VIDEO_FRAMES:
                raise ValueError("视频帧数请选择 17、49 或 121")
        inputs = int(self.image is not None) + int(self.source_job is not None)
        if inputs != int(self.mode == "image_to_video"):
            raise ValueError("图生视频必须提供一张参考图，其余模式不接受参考图")
        return self


def _kind(mode):
    """将固定任务类型映射到对应权重及产物扩展名。"""
    return "image" if mode == "text_to_image" else "video"


def _directory(job):
    """返回经过根目录限制的作业目录，不将客户端路径转交给文件系统。"""
    root = (settings.data / "generation").resolve()
    target = (root / UUID(job).hex).resolve()
    if not root.is_relative_to(settings.data) or target.parent != root:
        raise ValueError("生成目录超出项目数据目录")
    return target


def _artifact(job_dir, kind):
    """每个任务仅有一个固定名称的最终产物。"""
    return job_dir / ("result.png" if kind == "image" else "result.mp4")


def _runtime_ready(kind):
    """只有对应环境已安装并标记时才能接收任务。"""
    if not (RUNTIME / "bin/python").exists() or not (RUNTIME / f"{kind}.ready").is_file():
        return False
    try:
        import fcntl
        with (settings.run / "generation-install.lock").open("r") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except (FileNotFoundError, ImportError):
        pass
    return True


def _read_image(data):
    """检查参考图的内联格式和字节数；完整解码由隔离的生成进程负责。"""
    prefix, comma, encoded = data.partition(",")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        raw = b""
    signatures = {
        "data:image/png;base64": raw.startswith(b"\x89PNG\r\n\x1a\n"),
        "data:image/jpeg;base64": raw.startswith(b"\xff\xd8\xff"),
        "data:image/webp;base64": raw[:4] == b"RIFF" and raw[8:12] == b"WEBP",
    }
    if not comma or not signatures.get(prefix) or not 0 < len(raw) <= INPUT_LIMIT:
        raise HTTPException(422, "参考图须为不超过 8 MiB 的 PNG、JPEG 或 WebP")
    return raw


def _read_json(path):
    """读取独立进程原子写入的状态文件；缺失表示尚未写入。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _job_row(job):
    """取得指定任务持久状态，未知 ID 统一返回 404。"""
    with store.db() as connection:
        row = connection.execute("SELECT * FROM generation_jobs WHERE id=?", (job,)).fetchone()
    if row is None:
        raise HTTPException(404, "找不到生成任务")
    return row


def _view(row):
    """组装页面显示字段；参考图与真实文件路径从不进入 API。"""
    params = json.loads(row["params"])
    directory = _directory(row["id"])
    mode = params["mode"]
    result = None
    if row["status"] == "succeeded":
        result = _read_json(directory / "result.json").get("output")
        if result:
            result["url"] = f"/api/generation/{row['id']}/media"
    return {
        **{k: row[k] for k in ("id", "status", "created", "started", "finished", "gpu", "message")},
        **{key: params[key] for key in ("mode", "prompt", "size", "seed", "frames")},
        "progress": _read_json(directory / "progress.json") if row["status"] == "running" else None,
        "result": result,
        "kind": _kind(mode),
    }


@router.get("")
def state():
    """返回权重验证情况以及最近任务，供工作台自动刷新。"""
    with store.db() as connection:
        rows = connection.execute(
            """SELECT * FROM generation_jobs
               ORDER BY (status IN ('queued','running','cancelling')) DESC, created DESC LIMIT 20""",
        ).fetchall()
    return {"models": {
        kind: {**generation_assets.progress(kind), "runtime_ready": _runtime_ready(kind)}
        for kind in ("image", "video")
    }, "jobs": [_view(row) for row in rows]}


@router.post("", status_code=202)
def submit(request: GenerationRequest):
    """验证输入，事务内限制队列容量，把任务和参考图留在服务器。"""
    kind = _kind(request.mode)
    if not _runtime_ready(kind) or not generation_assets.verified(kind):
        raise HTTPException(503, "生成权重尚未校验或运行环境未就绪")
    if shutil.disk_usage(settings.data).free < 20 * GIB:
        raise HTTPException(409, "服务器磁盘可用空间不足 20 GiB")
    params = request.model_dump(mode="json", exclude={"image"})
    params["seed"] = request.seed if request.seed is not None else int.from_bytes(os.urandom(4), "big")
    reference = _read_image(request.image) if request.image is not None else None
    if request.source_job is not None:
        source = request.source_job.hex
        row = _job_row(source)
        artifact = _artifact(_directory(source), "image")
        if (row["status"] != "succeeded" or _kind(json.loads(row["params"])["mode"]) != "image"
                or not artifact.is_file() or artifact.is_symlink()):
            raise HTTPException(422, "所选任务没有可用的参考图")
        params["source_job"] = source
    job = uuid4().hex
    with store.db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        count = connection.execute(
            "SELECT COUNT(*) FROM generation_jobs WHERE status IN ('queued','running','cancelling')",
        ).fetchone()[0]
        if count >= MAX_QUEUED:
            raise HTTPException(429, "生成队列已满，请待现有任务完成后再提交")
        directory = _directory(job)
        directory.mkdir(parents=True, mode=0o700, exist_ok=False)
        if reference is not None:
            (directory / "reference").write_bytes(reference)
        connection.execute(
            "INSERT INTO generation_jobs(id,params,status,created) VALUES(?,?,'queued',?)",
            (job, json.dumps(params, ensure_ascii=False), time.time()),
        )
    return _view(_job_row(job))


@router.get("/{job_id}")
def job_status(job_id: UUID):
    """读取单个任务，可追踪被移出最近列表的任务。"""
    return _view(_job_row(job_id.hex))


@router.post("/{job_id}/cancel")
def cancel(job_id: UUID):
    """撤回待执行任务，或让调度器终止已经确认身份的本项目进程。"""
    with store.db() as connection:
        row = connection.execute(
            """UPDATE generation_jobs SET
                   status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END,
                   finished=CASE WHEN status='queued' THEN ? ELSE NULL END,
                   message=NULL
               WHERE id=? AND status IN ('queued','running')""",
            (time.time(), job_id.hex),
        )
        if row.rowcount != 1:
            raise HTTPException(409, "任务已结束或正在取消")
    return _view(_job_row(job_id.hex))


@router.get("/{job_id}/media")
def output(job_id: UUID, download: bool = False):
    """仅向登录会话提供已完成的固定作品；支持浏览器 MP4 范围请求。"""
    row = _job_row(job_id.hex)
    kind = _kind(json.loads(row["params"])["mode"])
    path = _artifact(_directory(job_id.hex), kind)
    if row["status"] != "succeeded" or not path.is_file() or path.is_symlink():
        raise HTTPException(404, "作品尚未生成")
    return FileResponse(
        path,
        media_type="image/png" if kind == "image" else "video/mp4",
        filename=f"yuanling-{job_id.hex[:10]}{path.suffix}" if download else None,
    )


def _finish(job, state, message=None, previous=None):
    """记录最终状态，任务完成后不再重试或重复加载。"""
    with store.db() as connection:
        connection.execute(
            """UPDATE generation_jobs SET status=?, finished=?, message=?
               WHERE id=? AND (? IS NULL OR status=?)""",
            (state, time.time(), message, job, previous, previous),
        )


def _is_job_process(process, job, root):
    """仅对账记录身份或实际命令参数属于当前作业的生成进程。"""
    record = _read_json(settings.run / "generation.json")
    if record.get("pid") == process.pid and record.get("job") == job:
        return True
    cmd = process.cmdline()
    return cmd[-4:-1] == ["-m", "backend.generation_runner", str(root)]


def _launch_recorded(job, root):
    """即使进程已经退出，也能凭作业回执区分启动前断电和实际执行失败。"""
    worker = _read_json(settings.run / "generation.json")
    child = _read_json(settings.run / "generation-job.child.json").get("cmdline", [])
    return (worker.get("job") == job or child[-4:-1] == ["-m", "backend.generation_runner", str(root)]
            or (root / "progress.json").is_file())


def _reconcile(row):
    """对账独立真实进程，能在管理网关重启后继续追踪同一个任务。"""
    job = row["id"]
    root = _directory(job)
    params = json.loads(row["params"])
    active = manager.active("generation")
    result = _read_json(root / "result.json")
    if not active:
        if not result and time.time() - row["started"] < 8:
            return
        if result.get("output") and _artifact(root, _kind(params["mode"])).is_file():
            _finish(job, "succeeded", previous=row["status"])
        elif row["status"] == "cancelling":
            _finish(job, "cancelled", previous="cancelling")
        elif result.get("error"):
            _finish(job, "failed", result["error"], previous="running")
        elif not _launch_recorded(job, root):
            with store.db() as connection:
                connection.execute(
                    """UPDATE generation_jobs SET status='queued', started=NULL, gpu=NULL,
                           message='网关中断了启动步骤，任务已重新排队'
                       WHERE id=? AND status='running'""", (job,),
                )
        else:
            _finish(job, "failed", "生成进程未成功启动或提前退出。可在运行日志查看原因。", previous="running")
        return
    if not _is_job_process(active, job, root):
        LOGGER.error("生成 PID 与作业记录不匹配：%s", job)
        return
    reason = None
    if row["status"] == "cancelling":
        reason = "已取消"
    elif time.time() - row["started"] > 45 * 60:
        reason = "超过 45 分钟执行上限，可尝试缩短视频或降低分辨率。"
    elif psutil.virtual_memory().available < settings.reserve:
        reason = "主机可用内存跌至保留线，已停止本次生成。"
    if reason:
        manager.terminate_record(settings.run / "generation.json")
        _finish(job, "cancelled" if row["status"] == "cancelling" else "failed", reason, previous=row["status"])


def _select_gpu(params):
    """按保守的内存与显存估算选卡，排除 Qwen4 的已配置显卡。"""
    if manager.active("model") and not manager.status()["ready"]:
        return None, "Qwen4 正在加载，等待主机内存分配稳定"
    video = _kind(params["mode"]) == "video"
    hd = video and params["size"] in HD_VIDEO_SIZES
    ram = (16 if video else 15) * GIB + settings.reserve
    vram = (24 if hd else 20 if video else 17) * GIB + settings.gpu_reserve
    available = psutil.virtual_memory().available
    if available < ram:
        return None, f"等待可用内存达到 {ram / GIB:g} GiB（当前 {available / GIB:.1f} GiB）"
    if shutil.disk_usage(settings.data).free < 20 * GIB:
        return None, "等待服务器磁盘留出 20 GiB 可用空间"
    config = store.get_config()
    candidates = [gpu for gpu in gpu_metrics()
                  if (not config or gpu["index"] != config.gpu_device) and gpu["free"] >= vram]
    if not candidates:
        return None, f"等待生成可用显卡留出 {vram / GIB:g} GiB 显存"
    return min(candidates, key=lambda gpu: (gpu["utilization"], -gpu["free"])), None


def _launch(row):
    """从队首启动一次真实任务，CUDA 与临时文件都约束在本项目。"""
    job = row["id"]
    params = json.loads(row["params"])
    kind = _kind(params["mode"])
    if _runtime_ready(kind) and generation_assets.verified(kind):
        gpu, reason = _select_gpu(params)
    else:
        gpu, reason = None, "等待生成环境安装或模型重新校验"
    if not gpu:
        with store.db() as connection:
            connection.execute("UPDATE generation_jobs SET message=? WHERE id=? AND status='queued' AND message IS NOT ?",
                               (reason, job, reason))
        return
    directory = _directory(job)
    source = params.pop("source_job")
    if source:
        params["reference"] = str(_artifact(_directory(source), "image"))
    elif (directory / "reference").is_file():
        params["reference"] = str(directory / "reference")
    else:
        params["reference"] = None
    (directory / "params.json").write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
    with store.db() as connection:
        changed = connection.execute(
            """UPDATE generation_jobs SET status='running', started=?, gpu=?, message=NULL
               WHERE id=? AND status='queued'""", (time.time(), gpu["index"], job),
        ).rowcount
    if not changed:
        return
    try:
        env = {
            "CUDA_VISIBLE_DEVICES": gpu_uuid(gpu["index"]), "OMP_NUM_THREADS": "4", "MKL_NUM_THREADS": "4",
            "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "TOKENIZERS_PARALLELISM": "false",
            "ADMIN_PASSWORD": "", "API_KEY": "", "HF_TOKEN": "", "HF_TOKEN_PATH": os.devnull,
        }
        manager.launch_worker("generation", [
            str(RUNTIME / "bin/python"), "-u", "-m", "backend.generation_runner",
            str(directory), str(generation_assets.model_root(kind)),
        ], env, extra={"job": job, "gpu": gpu["index"]})
    except (OSError, ValueError, subprocess.SubprocessError):
        LOGGER.exception("生成任务启动失败：%s", job)
        if not manager.active("generation"):
            _finish(job, "failed", "生成进程启动失败，可查看运行日志。", previous="running")


def _tick():
    """跨进程互斥调度；重启后的新网关不会启动重复 GPU worker。"""
    import fcntl

    with (settings.run / "generation-queue.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        with store.db() as connection:
            active = connection.execute(
                "SELECT * FROM generation_jobs WHERE status IN ('running','cancelling') LIMIT 1",
            ).fetchone()
            queued = connection.execute(
                "SELECT * FROM generation_jobs WHERE status='queued' ORDER BY created LIMIT 1",
            ).fetchone()
        if active:
            _reconcile(active)
        elif queued and not manager.active("generation"):
            with manager.operation_lock():
                _launch(queued)


async def scheduler():
    """轮询持久队列，调度故障留在日志并于下一轮重新对账。"""
    while True:
        try:
            await run_in_threadpool(_tick)
        except Exception:
            LOGGER.exception("生成队列轮询失败")
        await asyncio.sleep(3)
