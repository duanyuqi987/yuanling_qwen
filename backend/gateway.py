"""受认证的 OpenAI 网关；只代理当前受控模型，不伪造任何推理结果。"""

import json
import time
import math
import anyio
import httpx
from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
from . import store
from .manager import identity
from .settings import settings
from .media import normalize_video

active_requests = 0
ALLOWED = {"model", "messages", "stream", "stream_options", "max_tokens", "max_completion_tokens", "temperature", "top_p", "top_k", "presence_penalty", "frequency_penalty", "stop", "seed", "tools", "tool_choice", "response_format", "reasoning_effort"}


def validate_payload(payload, config):
    """限制请求结构、输出预算和媒体来源；拒绝未知后端控制参数与 SSRF URL。"""
    if not isinstance(payload, dict) or set(payload) - ALLOWED:
        raise HTTPException(422, "请求含不支持的参数")
    if "stream" in payload and not isinstance(payload["stream"], bool):
        raise HTTPException(422, "stream 必须是布尔值")
    for key, low, high in (("temperature", 0, 2), ("top_p", 0.000001, 1), ("presence_penalty", -2, 2), ("frequency_penalty", -2, 2)):
        if key in payload:
            value = payload[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
                raise HTTPException(422, f"{key} 必须是 {low}–{high} 的有限数值")
    if "top_k" in payload and (type(payload["top_k"]) is not int or not 0 <= payload["top_k"] <= 200):
        raise HTTPException(422, "top_k 必须是0–200的整数")
    if payload.get("model") != config.model_id:
        raise HTTPException(404, "模型 ID 与当前登记的真实量化模型不符")
    messages = payload.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= 256:
        raise HTTPException(422, "messages 必须包含 1–256 条消息")
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in {"system", "user", "assistant", "tool", "developer"}:
            raise HTTPException(422, "消息格式或角色无效")
        content = message.get("content")
        if content is None and message.get("tool_calls"):
            continue
        if isinstance(content, str):
            continue
        if not isinstance(content, list) or len(content) > 32:
            raise HTTPException(422, "content 必须是文本或最多 32 个内容项")
        for part in content:
            if not isinstance(part, dict):
                raise HTTPException(422, "内容项格式无效")
            if part.get("type") == "text" and isinstance(part.get("text"), str):
                continue
            if part.get("type") == "image_url":
                if not config.enable_vision:
                    raise HTTPException(422, "当前服务未启用视觉；图片能力尚未实测")
                url = part.get("image_url", {}).get("url", "")
                if not isinstance(url, str) or not url.startswith(("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,")):
                    raise HTTPException(422, "只接受 PNG/JPEG/WebP 的 base64 图片，禁止后端访问用户指定 URL")
                continue
            if part.get("type") == "input_video":
                video = part.get("input_video")
                if not config.enable_vision:
                    raise HTTPException(422, "视频抽帧需要先启用视觉编码器")
                if not isinstance(video, dict) or set(video) != {"data"} or not isinstance(video["data"], str):
                    raise HTTPException(422, "视频仅接受input_video.data的内联MP4 base64，不接受URL或路径")
                continue
            raise HTTPException(422, "不支持的媒体类型")
    tokens = payload.get("max_completion_tokens", payload.get("max_tokens", config.max_output))
    if isinstance(tokens, bool) or not isinstance(tokens, int) or not 1 <= tokens <= config.max_output:
        raise HTTPException(422, f"输出 token 必须在 1–{config.max_output} 范围内")
    effort = payload.get("reasoning_effort", config.reasoning_effort)
    if effort not in {"none", "low", "high", "xhigh"}:
        raise HTTPException(422, "reasoning_effort 仅接受 none/low/high/xhigh；是否有效仍需实测")
    result = {**payload, "max_tokens": tokens, "reasoning_effort": effort}
    result.pop("max_completion_tokens", None)
    defaults = {name: getattr(config, name) for name in ("temperature", "top_p", "top_k", "presence_penalty")}
    if effort == "none" and config.reasoning_effort != "none":
        defaults.update(temperature=0.7, top_p=0.8, top_k=20, presence_penalty=1.5)
    elif effort != "none" and config.reasoning_effort == "none":
        defaults.update(temperature=1.0, top_p=0.95, top_k=20, presence_penalty=0.0)
    for name, value in defaults.items():
        result.setdefault(name, value)
    if payload.get("stream"):
        result["stream_options"] = {"include_usage": True}
    return result


def record_request(started, first, usage, success, timings=None):
    """只存真实 usage 与网关时间；缺失 token 计数保留 None。"""
    with store.db() as c:
        timings = timings or {}
        c.execute("INSERT INTO requests(at,elapsed,ttft,input_tokens,output_tokens,success,prefill_tps,decode_tps,cache_tokens,processed_tokens) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (time.time(), time.monotonic() - started, first, usage.get("prompt_tokens"), usage.get("completion_tokens"), int(success),
                   timings.get("prompt_per_second"), timings.get("predicted_per_second"), timings.get("cache_n"), timings.get("prompt_n")))
        c.execute("DELETE FROM requests WHERE id NOT IN (SELECT id FROM requests ORDER BY id DESC LIMIT 10000)")


async def completion(payload):
    """转发非流式或 SSE 请求；始终在资源关闭时记录真实请求结果。"""
    global active_requests
    config = store.get_config()
    if not config or not identity(settings.run / "model.json"):
        raise HTTPException(503, "推理模型尚未运行，请在管理台下载、校验并启动")
    payload = validate_payload(payload, config)
    payload = await run_in_threadpool(normalize_video, payload, config)
    client = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=5), trust_env=False)
    started = time.monotonic()
    active_requests += 1
    response = None
    try:
        request = client.build_request("POST", f"http://127.0.0.1:{config.port}/v1/chat/completions", json=payload,
                                       headers={"Authorization": f"Bearer {settings.api_key}"})
        response = await client.send(request, stream=bool(payload.get("stream")))
        if response.status_code != 200:
            body = await response.aread()
            raise HTTPException(response.status_code, body.decode("utf-8", errors="replace")[:2000])
        if not payload.get("stream"):
            data = response.json()
            record_request(started, None, data.get("usage", {}), True, data.get("timings"))
            await client.aclose()
            active_requests -= 1
            return JSONResponse(data)
    except (httpx.HTTPError, HTTPException, ValueError) as error:
        try:
            with anyio.CancelScope(shield=True):
                with anyio.move_on_after(5):
                    await client.aclose()
        finally:
            active_requests -= 1
            record_request(started, None, {}, False)
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(502, "推理后端连接失败，请查看模型日志") from error
    except BaseException:
        # 客户端在等待上游首包时取消，也必须释放连接和活动计数。
        try:
            with anyio.CancelScope(shield=True):
                with anyio.move_on_after(5):
                    if response is not None:
                        await response.aclose()
                    await client.aclose()
        finally:
            active_requests -= 1
            record_request(started, None, {}, False)
        raise

    async def stream():
        """按 SSE 行转发并观察 usage；断开连接时关闭上游，不生成假完成标记。"""
        global active_requests
        usage, first, done, timings = {}, None, False, {}
        try:
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    value = line[6:]
                    if value == "[DONE]":
                        done = True
                    else:
                        try:
                            chunk = json.loads(value)
                            usage = chunk.get("usage") or usage
                            timings = chunk.get("timings") or timings
                            delta = (chunk.get("choices") or [{}])[0].get("delta", {})
                            if first is None and (delta.get("content") or delta.get("reasoning_content") or delta.get("tool_calls")):
                                first = time.monotonic() - started
                        except (ValueError, TypeError, IndexError):
                            pass
                yield (line + "\n").encode("utf-8")
        except httpx.HTTPError:
            yield b'data: {"error":{"message":"upstream stream interrupted","type":"upstream_error"}}\n\n'
        finally:
            try:
                with anyio.CancelScope(shield=True):
                    with anyio.move_on_after(5):
                        await response.aclose()
                        await client.aclose()
            finally:
                active_requests -= 1
                record_request(started, first, usage, done, timings)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
