"""验证真实边界行为；不以模拟推理替代模型验收。"""

import hashlib
import json
import time
from contextlib import nullcontext
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from backend import download, gateway, generation, main, manager, store
from backend.resources import memory_budget
from backend.schemas import ModelConfig
from backend.settings import settings


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """隔离所有写入和凭据，防止测试接触部署数据或真实模型。"""
    for name in ("data", "models", "logs", "run"):
        path = tmp_path / name
        path.mkdir()
        monkeypatch.setattr(settings, name, path)
    monkeypatch.setattr(settings, "admin_password", "test-password-only-123")
    monkeypatch.setattr(settings, "api_key", "test-api-key-only-abcdefghijklmnopqrstuvwxyz")
    monkeypatch.setattr(manager, "operation_lock", nullcontext)
    store.initialize()
    with TestClient(main.app) as client:
        yield client


def authenticate(client):
    """为测试建立真实 HttpOnly 登录会话。"""
    response = client.post("/api/login", json={"password": settings.admin_password})
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]


def test_authentication_and_logout(isolated):
    """管理端拒绝匿名访问，注销会话立即失效。"""
    assert isolated.get("/api/config").status_code in {401, 405}
    assert isolated.get("/api/session").status_code == 401
    assert isolated.get("/v1/models").status_code == 401
    authenticate(isolated)
    assert isolated.get("/api/session").status_code == 200
    isolated.post("/api/logout")
    assert isolated.get("/api/session").status_code == 401


def test_generation_queue_and_private_results(isolated, monkeypatch):
    """真实 SQLite 队列拒绝越权、未知文件来源和满队列，完成作品支持范围读取。"""
    path = "/api/generation"
    request = {"mode": "text_to_image", "prompt": "测试队列", "seed": 0}
    assert isolated.get(path).status_code == 401
    assert isolated.post(path, json=request).status_code == 401
    authenticate(isolated)
    assert isolated.post(path, json=request).status_code == 503
    monkeypatch.setattr(generation, "_runtime_ready", lambda _: True)
    monkeypatch.setattr(generation.generation_assets, "verified", lambda _: True)
    monkeypatch.setattr(generation, "_select_gpu", lambda _: (None, "等候测试资源"))
    monkeypatch.setattr(generation.shutil, "disk_usage", lambda _: SimpleNamespace(free=30 * 2**30))
    response = isolated.post(path, json={**request, "image": "data:image/png;base64,not-a-real-file"})
    assert response.status_code == 422
    assert "not-a-real-file" not in response.text
    monkeypatch.setattr(generation, "MAX_QUEUED", 1)
    pending = isolated.post(path, json=request)
    assert pending.status_code == 202
    job = pending.json()
    assert job["status"] == "queued" and job["seed"] == 0
    assert isolated.post(path, json=request).status_code == 429
    artifact = f"{path}/{job['id']}/media"
    assert isolated.get(artifact).status_code == 404
    assert isolated.post(f"{path}/{job['id']}/cancel").json()["status"] == "cancelled"
    next_job = isolated.post(path, json=request).json()
    key = next_job["id"]
    # 写入最小文件测试私有 HTTP 服务；不作为生成模型验收证据。
    (generation._directory(key) / "result.png").write_bytes(b"fixture")
    generation._finish(key, "succeeded")
    artifact = f"{path}/{key}/media"
    ranged = isolated.get(artifact, headers={"Range": "bytes=0-2"})
    assert ranged.status_code == 206 and ranged.content == b"fix"
    isolated.post("/api/logout")
    assert isolated.get(artifact).status_code == 401


def test_restart_requeues_job_without_launch_receipt(isolated, monkeypatch):
    """网关在领取任务后、启动进程前退出时，已接收的请求可以恢复排队。"""
    authenticate(isolated)
    monkeypatch.setattr(generation, "_runtime_ready", lambda _: True)
    monkeypatch.setattr(generation.generation_assets, "verified", lambda _: True)
    monkeypatch.setattr(generation.manager, "active", lambda _: None)
    monkeypatch.setattr(generation, "_select_gpu", lambda _: (None, "等候测试资源"))
    monkeypatch.setattr(generation.shutil, "disk_usage", lambda _: SimpleNamespace(free=30 * 2**30))
    job = isolated.post("/api/generation", json={"mode": "text_to_video", "prompt": "恢复队列"}).json()
    with store.db() as connection:
        connection.execute("UPDATE generation_jobs SET status='running', started=? WHERE id=?",
                           (time.time() - 10, job["id"]))
    generation._reconcile(generation._job_row(job["id"]))
    assert isolated.get(f"/api/generation/{job['id']}").json()["status"] == "queued"


def test_api_key_and_no_fake_models(isolated):
    """正确密钥能查空列表，未运行模型的请求明确失败。"""
    headers = {"Authorization": f"Bearer {settings.api_key}"}
    assert isolated.get("/v1/models", headers=headers).json()["data"] == []
    response = isolated.post("/v1/chat/completions", headers=headers, json={"model": ModelConfig().model_id, "messages": [{"role": "user", "content": "你好"}]})
    assert response.status_code == 503
    assert "error" in response.json()


def test_csrf_and_secret_redaction(isolated, monkeypatch):
    """跨源请求被拒绝；管理响应和日志不会公开 API 密钥。"""
    authenticate(isolated)
    response = isolated.put("/api/config", json={}, headers={"Origin": "https://evil.invalid"})
    assert response.status_code == 403
    monkeypatch.setattr(main, "snapshot", lambda: metrics())
    overview = isolated.get("/api/overview")
    assert overview.status_code == 200
    assert settings.api_key not in overview.text
    (settings.logs / "model.log").write_text(settings.api_key)
    assert "[REDACTED]" in isolated.get("/api/logs").text
    assert isolated.get("/api/logs?kind=../../.env").status_code == 422


def test_config_rejects_foreign_weights_and_unsupported_features(isolated):
    """清单外权重与未实现能力都不能冒充已登记的 Qwen4。"""
    authenticate(isolated)
    assert isolated.put("/api/config", json={"model_path": "other/model.gguf"}).status_code == 422
    assert isolated.put("/api/config", json={"backend": "vllm"}).status_code == 422
    assert isolated.put("/api/config", json={"model_path": "../secret.gguf"}).status_code == 422
    assert isolated.put("/api/config", json={"port": settings.port}).status_code == 422
    assert isolated.put("/api/config", json={"shell": "anything"}).status_code == 422


def test_deletion_survives_initialize(isolated):
    """删除登记后重新初始化不会偷偷恢复模型。"""
    authenticate(isolated)
    assert isolated.post("/api/model/delete", json={"confirm": True}).status_code == 200
    store.initialize()
    assert store.get_config() is None


def test_paths_and_symlink_escape(isolated, tmp_path):
    """根目录边界按解析后的真实路径核验。"""
    with pytest.raises(ValueError):
        settings.model_path("../outside.gguf")
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (settings.models / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("当前 Windows 用户没有符号链接权限；Linux 上运行本项")
    with pytest.raises(ValueError):
        settings.model_path("link/model.gguf")


def metrics(available=128 * 2**30, gpu_free=48 * 2**30):
    """为预算边界测试提供明确标注的固定资源输入。"""
    return {"memory": {"available": available, "total": 256 * 2**30}, "gpus": [{"index": 2, "free": gpu_free}]}


def test_memory_guard_rejects_low_ram_and_vram(isolated):
    """资源不足时预算明确拒绝，足够时返回拆分的估计值。"""
    weights = sum(i["size"] for i in download.manifest()["files"])
    config = ModelConfig()
    assert not memory_budget(config, weights, metrics(1024))["allowed"]
    assert not memory_budget(config, weights, metrics(gpu_free=1024))["allowed"]
    assert memory_budget(config, weights, metrics())["allowed"]
    assert memory_budget(config, weights, metrics())["estimated"]


def test_verification_rejects_missing_file(isolated):
    """缺失文件不能生成已校验标记。"""
    assert not download.verified()
    with pytest.raises(ValueError, match="未完成"):
        download.verify()
    assert not (settings.data / "verification.json").exists()


def test_media_ssrf_and_payload_controls(isolated):
    """拒绝任意后端参数、远程图片 URL 和未实现的视频输入。"""
    config = ModelConfig(enable_vision=True)
    base = {"model": config.model_id, "messages": [{"role": "user", "content": "你好"}]}
    assert gateway.validate_payload(base, config)["max_tokens"] == config.max_output
    nonthinking = gateway.validate_payload({**base, "reasoning_effort": "none"}, config)
    assert nonthinking["temperature"] == 0.7 and nonthinking["top_p"] == 0.8 and nonthinking["presence_penalty"] == 1.5
    for extra in [{"max_tokens": 9999999}, {"model": "other"}, {"system_command": "x"}, {"temperature": float("nan")}, {"top_k": "20"}, {"stream": "false"}]:
        with pytest.raises(main.HTTPException):
            gateway.validate_payload({**base, **extra}, config)
    for part in [{"type": "image_url", "image_url": {"url": "http://127.0.0.1/private"}}, {"type": "input_video", "input_video": {"url": "file:///etc/passwd"}}]:
        with pytest.raises(main.HTTPException):
            gateway.validate_payload({**base, "messages": [{"role": "user", "content": [part]}]}, config)


def test_expired_session(isolated):
    """过期会话不能继续访问，即使 cookie 仍在浏览器中。"""
    authenticate(isolated)
    with store.db() as c:
        c.execute("UPDATE sessions SET expires=?", (time.time() - 1,))
    assert isolated.get("/api/session").status_code == 401


def test_relay_refuses_existing_model_or_download(isolated, monkeypatch):
    """本机中继不得抢占已运行的推理、下载或校验任务。"""
    monkeypatch.setattr(manager, "identity", lambda p: object() if p.name == "model.json" else None)
    with pytest.raises(ValueError, match="推理仍在运行"):
        manager.begin_relay()
    monkeypatch.setattr(manager, "identity", lambda p: object() if p.name == "download.json" else None)
    with pytest.raises(ValueError, match="已有下载"):
        manager.begin_relay()


def test_relay_disk_guard(isolated, monkeypatch):
    """中继在稀疏文件创建之前检查完整目标体积和保留空间。"""
    monkeypatch.setattr(manager.shutil, "disk_usage", lambda _: SimpleNamespace(free=1024))
    with pytest.raises(ValueError, match="磁盘不足"):
        manager.begin_relay()


def test_cache_cleanup_is_local_and_recursive(isolated, tmp_path):
    """确认清理能覆盖嵌套缓存，且不涉及下载权重或数据目录其他文件。"""
    cache = settings.data / "inference-cache" / "nested"
    cache.mkdir(parents=True)
    (cache / "fixture.cache").write_bytes(b"cache fixture")
    outside = settings.data / "keep.txt"
    outside.write_bytes(b"keep")
    authenticate(isolated)
    response = isolated.post("/api/model/clear-cache", json={"confirm": True})
    assert response.status_code == 200
    assert not (cache / "fixture.cache").exists()
    assert outside.read_bytes() == b"keep"
