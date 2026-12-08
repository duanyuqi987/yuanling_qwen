"""管理台与 OpenAI 网关入口；静态页面和 API 共用同源认证。"""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
from contextlib import asynccontextmanager, suppress
from urllib.parse import urlparse
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from . import autostart, download, gateway, generation, manager, store
from .resources import memory_budget, snapshot
from .schemas import Confirmation, Login, ModelConfig, StartRequest
from .settings import PROJECT, settings

login_attempts = {}


@asynccontextmanager
async def lifespan(_app):
    """初始化持久化状态；缺少凭据时拒绝启动管理服务。"""
    if len(settings.admin_password) < 12 or len(settings.api_key) < 24:
        raise RuntimeError("请先运行 scripts/install.sh 生成管理密码和 API Key")
    store.initialize()
    scheduler = asyncio.create_task(generation.scheduler())
    try:
        yield
    finally:
        scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler


app = FastAPI(title="本地模型管理", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security(request: Request, call_next):
    """限制请求体和跨源变更，并为所有响应添加浏览器安全头。"""
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "拒绝跨源状态变更"}, status_code=403)
    try:
        length = int(request.headers.get("content-length", "0"))
    except ValueError:
        return JSONResponse({"detail": "Content-Length 无效"}, status_code=400)
    if length > settings.max_body:
        return JSONResponse({"detail": "请求体超过 16 MiB 限制"}, status_code=413)
    # 逐块计数，防止分块传输绕过 Content-Length 检查。
    if request.method in {"POST", "PUT", "PATCH"}:
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > settings.max_body:
                return JSONResponse({"detail": "请求体超过 16 MiB 限制"}, status_code=413)
        request._body = bytes(body)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'"
    if request.url.path.startswith(("/api/", "/v1/")):
        response.headers["Cache-Control"] = "no-store"
    return response


def session_valid(request: Request):
    """验证不可逆摘要保存的会话；不在响应中暴露原始会话值。"""
    token = request.cookies.get("yl_session", "")
    if not token:
        return False
    with store.db() as c:
        row = c.execute("SELECT expires FROM sessions WHERE digest=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
    return bool(row and row[0] > time.time())


def require_admin(request: Request):
    """管理 API 必须使用登录会话。"""
    if not session_valid(request):
        raise HTTPException(401, "请先登录管理台")


app.include_router(generation.router, prefix="/api/generation", dependencies=[Depends(require_admin)])


def require_inference(request: Request):
    """推理接口接受环境 API Key，或同源管理台会话。"""
    header = request.headers.get("authorization", "")
    expected = f"Bearer {settings.api_key}"
    if not (settings.api_key and hmac.compare_digest(header.encode(), expected.encode())) and not session_valid(request):
        raise HTTPException(401, "无效的 API Key")


@app.get("/health")
def health():
    """网关存活探针；不等同于模型已就绪。"""
    return {"status": "ok", "service": "yuanling-qwen-manager", "version": "0.1.0"}


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    """有限频率验证管理密码并设置八小时 HttpOnly 会话。"""
    peer = request.client.host if request.client else "unknown"
    now = time.time()
    recent = [t for t in login_attempts.get(peer, []) if t > now - 60]
    if len(recent) >= 10:
        raise HTTPException(429, "登录尝试过多，请一分钟后重试")
    if len(login_attempts) > 1000:
        login_attempts.clear()
    login_attempts[peer] = [*recent, now]
    if not settings.admin_password or not hmac.compare_digest(body.password.encode(), settings.admin_password.encode()):
        raise HTTPException(401, "管理密码错误")
    token = secrets.token_urlsafe(40)
    with store.db() as c:
        c.execute("DELETE FROM sessions WHERE expires<?", (now,))
        c.execute("INSERT INTO sessions VALUES(?,?)", (hashlib.sha256(token.encode()).hexdigest(), now + 8 * 3600))
    response.set_cookie("yl_session", token, max_age=8 * 3600, httponly=True, samesite="strict", secure=request.url.scheme == "https")
    return {"authenticated": True}


@app.get("/api/session", dependencies=[Depends(require_admin)])
def session():
    """检查当前管理会话。"""
    return {"authenticated": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    """撤销服务端会话并清理 cookie。"""
    with store.db() as c:
        c.execute("DELETE FROM sessions WHERE digest=?", (hashlib.sha256(request.cookies.get("yl_session", "").encode()).hexdigest(),))
    response.delete_cookie("yl_session")
    return {"authenticated": False}


@app.get("/api/overview", dependencies=[Depends(require_admin)])
def overview():
    """汇总真实主机、模型、下载、事件和请求指标；缺失性能数据为 None。"""
    state = manager.status()
    resources = snapshot()
    config = store.get_config()
    files = download.file_status()
    with store.db() as c:
        recent = [dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 12")]
        stats = dict(c.execute("SELECT COUNT(*) requests, SUM(input_tokens) input_tokens, SUM(output_tokens) output_tokens, AVG(ttft) ttft, AVG(prefill_tps) prefill, AVG(decode_tps) decode, SUM(cache_tokens) cache_tokens, SUM(processed_tokens) processed_tokens FROM requests WHERE success=1").fetchone())
    cache_total = (stats["cache_tokens"] or 0) + (stats["processed_tokens"] or 0)
    cache_hit = stats["cache_tokens"] / cache_total * 100 if cache_total and stats["cache_tokens"] is not None else None
    return {"system": resources, "model": state if config else None, "model_count": int(config is not None), "files": files,
            "provenance": download.manifest(), "events": recent, "validations": store.validations(),
            "metrics": {**stats, "active_requests": gateway.active_requests, "queue": None, "cache_hit": cache_hit},
            "budget": memory_budget(config, sum(i["size"] for i in files), resources) if config else None,
            "network": {"host": settings.host, "port": settings.port, "lan": settings.host not in {"127.0.0.1", "localhost", "::1"}},
            "capabilities": {"text": "text" in store.validations(), "image": bool(config and config.enable_vision and "image" in store.validations()), "video": bool(config and config.enable_vision and "video-frames" in store.validations()), "mtp": bool(config and config.enable_mtp and "mtp" in store.validations())},
            "autostart": autostart.status(),
            "parameter_support": {"enable_mtp": "实验配置：内置draft-mtp，最多2个草稿Token；需启动和生成测试，不承诺加速", "auto_start": "用户级systemd；仅在总线和Linger已可用时允许启用，默认关闭，不自动下载或抢占资源", "video": "视频为FFmpeg抽取至多8帧，无音轨；不是原生连续视频输入，仍需实测", "kv_cache": "当前仅验证 f16 参数路径", "reasoning_effort": "none/low/high/xhigh 接受并传给后端；模型效果需实测"}}


@app.put("/api/config", dependencies=[Depends(require_admin)])
def configure(config: ModelConfig):
    """停止状态才允许修改配置；再次检查路径、端口和输出预算。"""
    with manager.operation_lock():
        if manager.active("model") or manager.active("download"):
            raise HTTPException(409, "请先停止推理并等待下载/校验结束")
        try:
            settings.model_path(config.model_path)
            if config.model_path != "qwen4/" + download.manifest()["files"][0]["path"]:
                raise ValueError("当前登记仅接受固定清单中的 Qwen4 主分片；模型根目录请通过 MODEL_ROOT 配置")
            if config.port == settings.port or config.max_output >= config.context_length:
                raise ValueError("后端端口不能与网关相同，最大输出必须小于上下文")
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        previous = store.get_config()
        if config.auto_start != bool(previous and previous.auto_start):
            try:
                autostart.set_enabled(config.auto_start)
            except ValueError as error:
                raise HTTPException(409, str(error)) from error
        store.save_config(config)
        store.event("config", "模型配置已保存")
    return config.model_dump()


@app.post("/api/model/start", dependencies=[Depends(require_admin)])
def start(body: StartRequest):
    """执行受控启动，资源或模型条件不满足时返回明确错误。"""
    try:
        return manager.start(body.context_trial)
    except ValueError as error:
        store.event("error", str(error))
        raise HTTPException(409, str(error)) from error


@app.post("/api/model/{action}", dependencies=[Depends(require_admin)])
def action(action: str, body: Confirmation):
    """执行固定操作白名单；不接受任何命令或外部路径。"""
    try:
        if action == "download":
            return manager.run_download()
        if action == "verify":
            return manager.run_download(verify_only=True)
        if action == "stop":
            return manager.stop()
        if action == "restart":
            manager.stop()
            return manager.start()
        if action == "cancel-download":
            with manager.operation_lock():
                manager.terminate_record(settings.run / "download.json")
            return {"state": "stopped", "message": "已保留断点文件，可继续下载"}
        if action in {"clear-cache", "delete"}:
            with manager.operation_lock():
                if manager.active("model") or manager.active("download"):
                    raise ValueError("请先停止推理并等待下载任务结束")
                if action == "delete":
                    config = store.get_config()
                    if config and config.auto_start:
                        autostart.set_enabled(False)
                    with store.db() as c:
                        c.execute("DELETE FROM models WHERE id='qwen4'")
                    store.event("delete", "已删除登记，权重文件保留")
                else:
                    # 仅清理本项目专属的运行缓存，绝不删除共享 HF 缓存或权重。
                    cache = settings.data / "inference-cache"
                    if cache.is_symlink() or not cache.resolve().is_relative_to(settings.data):
                        raise ValueError("缓存目录身份不符，拒绝清理")
                    if cache.exists():
                        for file in cache.rglob("*"):
                            if file.is_file() and not file.is_symlink() and file.resolve().is_relative_to(cache.resolve()):
                                file.unlink()
                    store.event("cache", "已清理本项目推理缓存；内存 KV 随推理进程停止释放")
            return {"state": "ok"}
        raise HTTPException(404, "不支持的操作")
    except ValueError as error:
        store.event("error", str(error))
        raise HTTPException(409, str(error)) from error


@app.get("/api/logs", dependencies=[Depends(require_admin)])
def logs(kind: str = "model"):
    """只允许读取固定日志末尾 64 KiB，防止任意路径访问和无界读取。"""
    if kind not in {"model", "download", "manager", "generation", "generation-download-image", "generation-download-video", "generation-install"}:
        raise HTTPException(422, "日志类型无效")
    path = settings.logs / f"{kind}.log"
    text = "暂无日志"
    if path.is_file():
        with path.open("rb") as handle:
            handle.seek(max(0, path.stat().st_size - 65536))
            text = handle.read(65536).decode("utf-8", errors="replace")
    # 第三方异常若意外带出凭据，输出前再次脱敏。
    for secret in (settings.api_key, settings.admin_password, os.getenv("HF_TOKEN")):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return {"kind": kind, "text": text}


@app.get("/api/model-info", dependencies=[Depends(require_inference)])
def model_info():
    """返回实际登记与运行状态，明确区分官方模型和社区量化来源。"""
    return {**manager.status(), "provenance": download.manifest(), "native_context": 1048576, "validations": store.validations()}


@app.get("/v1/models", dependencies=[Depends(require_inference)])
def models():
    """只列出真实已就绪的推理模型，未加载时 data 为空。"""
    status = manager.status()
    return {"object": "list", "data": [{"id": status["config"]["model_id"], "object": "model", "created": 0, "owned_by": "local"}] if status["ready"] else []}


@app.post("/v1/chat/completions", dependencies=[Depends(require_inference)])
async def chat(request: Request):
    """仅把合法 JSON 交给网关，错误也保留 OpenAI 风格结构。"""
    try:
        payload = await request.json()
    except ValueError as error:
        raise HTTPException(400, "请求必须是 JSON") from error
    return await gateway.completion(payload)


@app.exception_handler(HTTPException)
async def errors(request: Request, error: HTTPException):
    """将推理错误转换成 OpenAI 错误对象，管理 API 保持 detail 字段。"""
    if request.url.path.startswith("/v1/"):
        return JSONResponse({"error": {"message": str(error.detail), "type": "local_model_error", "code": error.status_code}}, status_code=error.status_code)
    return JSONResponse({"detail": error.detail}, status_code=error.status_code)


@app.exception_handler(RequestValidationError)
async def request_errors(request: Request, error: RequestValidationError):
    """生成请求校验失败时避免把提示词或参考图返回到错误响应。"""
    if request.url.path.startswith("/api/generation"):
        messages = [item["msg"].removeprefix("Value error, ") for item in error.errors()[:3]]
        return JSONResponse({"detail": "；".join(messages)}, status_code=422)
    return await request_validation_exception_handler(request, error)


dist = PROJECT / "frontend/dist"
if (dist / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")


@app.get("/")
def index():
    """提供构建后的单页控制台；未构建时明确提示。"""
    if not (dist / "index.html").is_file():
        return JSONResponse({"detail": "请先在 frontend 执行 npm ci && npm run build"}, status_code=503)
    return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
