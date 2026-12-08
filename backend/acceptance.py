"""对真实服务执行可重复的验收；未加载模型的测试明确记录为 blocked。"""

import base64
import json
import struct
import subprocess
import tempfile
from pathlib import Path
import sys
import time
import zlib
from datetime import datetime
from zoneinfo import ZoneInfo
import httpx
import psutil
from . import store
from .settings import settings


def png_fixture():
    """生成明确标注的 128×128 红色 PNG 测试图，无外部图片依赖。"""
    def chunk(kind, data):
        """构造标准 PNG 数据块并附 CRC32。"""
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * 128 for _ in range(128))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 128, 128, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def run():
    """测量健康、认证与推理；报告中不保存 API Key 或管理密码。"""
    host = settings.host if settings.host not in {"0.0.0.0", "::"} else "127.0.0.1"
    base = f"http://{host}:{settings.port}"
    records = []
    output = settings.data / ("benchmark-results.json" if "--benchmark" in sys.argv else "acceptance-results.json")

    def save(name, state, detail):
        """逐项落盘，长时间测试中途失败仍保留已完成结果。"""
        records.append({"name": name, "state": state, "detail": detail})
        data = {"at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(), "base_url": base, "results": records}
        output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{state.upper()} {name}: {str(detail)[:250]}", flush=True)

    headers = {"Authorization": f"Bearer {settings.api_key}"}
    with httpx.Client(timeout=300, trust_env=False) as client:
        response = client.get(base + "/health")
        save("gateway_health", "passed" if response.status_code == 200 else "failed", response.json())
        unauthorized = client.get(base + "/v1/models")
        save("api_key_auth", "passed" if unauthorized.status_code == 401 else "failed", {"without_key_status": unauthorized.status_code})
        models = client.get(base + "/v1/models", headers=headers)
        save("models_endpoint", "passed" if models.status_code == 200 else "failed", models.json())
        client.post(base + "/api/login", json={"password": settings.admin_password}).raise_for_status()
        overview = client.get(base + "/api/overview").json()
        total = overview["system"]["memory"]["total"]
        honest = total == psutil.virtual_memory().total and settings.api_key not in json.dumps(overview)
        save("management_data_truth", "passed" if honest else "failed", {"reported_total_bytes": total, "actual_total_bytes": psutil.virtual_memory().total})
        if not models.json().get("data"):
            for name in ("text_nonstream", "text_stream_sse", "chinese", "english", "long_input", "structured_output", "tool_call", "reasoning_effort", "image", "video", "model_restart", "model_crash_recovery"):
                save(name, "blocked", "真实模型未就绪；未调用模拟模型，未将本项计为通过")
            return 2
        config = overview["model"]["config"]
        model_id = config["model_id"]

        def ask(name, text, **options):
            """调用真实模型并保留输出、usage 和耗时，调用异常记为失败。"""
            start = time.monotonic()
            payload = {"model": model_id, "messages": [{"role": "user", "content": text}], "max_tokens": min(256, config["max_output"]), "reasoning_effort": "none", **options}
            try:
                response = client.post(base + "/v1/chat/completions", headers=headers, json=payload)
                data = response.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content")
                valid = response.status_code == 200 and bool(content or data.get("choices", [{}])[0].get("message", {}).get("tool_calls"))
                detail = {"http": response.status_code, "elapsed_s": time.monotonic() - start, "response": data}
                save(name, "passed" if valid else "failed", detail)
                return data if valid else None
            except (httpx.HTTPError, ValueError) as error:
                save(name, "failed", str(error))
                return None

        if "--benchmark" in sys.argv:
            for repeat in range(3):
                ask(f"benchmark:{repeat + 1}", "请用中文简要解释推理服务如何处理请求。", max_tokens=min(128, config["max_output"]))
            return int(any(r["state"] == "failed" for r in records))

        chinese = ask("chinese", "中国的首都是哪里？请只回答城市名称。")
        if chinese and "北京" in chinese["choices"][0]["message"].get("content", ""):
            store.validate_capability("text", {"test": "chinese", "file": str(output), "model_id": model_id})
        ask("english", "What is 2 plus 2? Reply with one short sentence in English.")
        ask("text_nonstream", "用一句话解释什么是大语言模型。")
        long_text = "这是长输入测试的背景材料，其中的校验短语是银杏桥。" * 600 + "\n只回答材料中的校验短语。"
        ask("long_input", long_text)
        structured = ask("structured_output", '返回JSON对象，city为北京，country为中国。', response_format={"type": "json_schema", "json_schema": {"name": "city", "strict": True, "schema": {"type": "object", "properties": {"city": {"type": "string"}, "country": {"type": "string"}}, "required": ["city", "country"], "additionalProperties": False}}})
        if structured:
            try:
                parsed = json.loads(structured["choices"][0]["message"]["content"])
                save("structured_json_parse", "passed" if set(parsed) == {"city", "country"} else "failed", parsed)
            except ValueError as error:
                save("structured_json_parse", "failed", str(error))
        ask("tool_call", "查询北京的天气，请调用get_weather函数。", tools=[{"type": "function", "function": {"name": "get_weather", "description": "查询城市天气", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}], tool_choice={"type": "function", "function": {"name": "get_weather"}})
        for effort in ("none", "low", "high", "xhigh"):
            ask(f"reasoning_effort:{effort}", "13乘以7等于多少？简短回答。", reasoning_effort=effort, max_tokens=min(512, config["max_output"]))
        try:
            started, first, chunks, done, text = time.monotonic(), None, 0, False, ""
            with client.stream("POST", base + "/v1/chat/completions", headers=headers, json={"model": model_id, "messages": [{"role": "user", "content": "请用中文说你好。"}], "max_tokens": 128, "reasoning_effort": "none", "stream": True}) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    if line[6:] == "[DONE]":
                        done = True
                        continue
                    data = json.loads(line[6:])
                    delta = data.get("choices", [{}])[0].get("delta", {}) if data.get("choices") else {}
                    content = delta.get("content", "")
                    if content:
                        first = first if first is not None else time.monotonic() - started
                        text += content
                        chunks += 1
            save("text_stream_sse", "passed" if done and text else "failed", {"done": done, "content_chunks": chunks, "ttft_s": first, "elapsed_s": time.monotonic() - started, "text": text})
        except (httpx.HTTPError, ValueError) as error:
            save("text_stream_sse", "failed", str(error))
        if config["enable_vision"]:
            picture = "data:image/png;base64," + base64.b64encode(png_fixture()).decode()
            answer = ask("image", [{"type": "text", "text": "这张图片的主要颜色是什么？只回答颜色。"}, {"type": "image_url", "image_url": {"url": picture}}])
            if answer and any(x in answer["choices"][0]["message"].get("content", "").lower() for x in ("红", "red")):
                store.validate_capability("image", {"fixture": "128x128 synthetic red PNG", "file": str(output), "model_id": model_id})
        else:
            save("image", "blocked", "当前未加载视觉编码器，需要启用后重启并执行真实图片输入")
        if config["enable_vision"]:
            try:
                with tempfile.TemporaryDirectory(prefix="video-acceptance-", dir=settings.data) as temp:
                    path = Path(temp) / "red.mp4"
                    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i", "color=red:s=128x128:r=4:d=2", "-c:v", "mpeg4", "-threads", "1", str(path)], check=True, timeout=10)
                    video = base64.b64encode(path.read_bytes()).decode()
                    answer = ask("video_frames", [{"type": "input_video", "input_video": {"data": video}}, {"type": "text", "text": "这个视频的画面主要是什么颜色？只回答颜色。"}])
                    if answer and any(x in answer["choices"][0]["message"].get("content", "").lower() for x in ("红", "red")):
                        store.validate_capability("video-frames", {"fixture": "2-second synthetic red MP4, extracted frames, no audio", "file": str(output), "model_id": model_id})
            except (OSError, subprocess.SubprocessError) as error:
                save("video_frames", "failed", str(error))
        else:
            save("video_frames", "blocked", "需加载视觉编码器；视频实现为抽帧，不是原生连续视频")
    return int(any(r["state"] == "failed" for r in records))


if __name__ == "__main__":
    sys.exit(run())
