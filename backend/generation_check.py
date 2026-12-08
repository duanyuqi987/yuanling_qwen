"""在正在运行的管理台提交真实生成样例，检查输出格式、帧和访问控制。"""

import argparse
import hashlib
import json
import subprocess
import time

import httpx

from . import generation, manager
from .settings import settings

PATH = "/api/generation"


def _wait(read, seconds, message):
    """轮询服务器状态；兑现不了条件时保留明确失败，不伪造样例。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            value = read()
        except httpx.TransportError:
            value = None
        if value:
            return value
        time.sleep(3)
    raise RuntimeError(message)


def _ready(client, kind, seconds):
    """只在实际校验与运行环境同时就绪后提交样例。"""
    def read():
        response = client.get(PATH)
        if response.status_code == 503:
            return None
        response.raise_for_status()
        model = response.json()["models"][kind]
        return model if model["verified"] and model["runtime_ready"] else None
    return _wait(read, seconds, f"{kind} 权重或运行环境未就绪")


def _job(client, params):
    """使用正式队列入口执行正常任务，等待实际生成成功或明确失败。"""
    response = client.post(PATH, json=params)
    response.raise_for_status()
    job = response.json()["id"]
    print(f"已提交 {params['mode']}：{job}", flush=True)

    def read():
        response = client.get(f"{PATH}/{job}")
        response.raise_for_status()
        state = response.json()
        if state["status"] in {"failed", "cancelled"}:
            raise RuntimeError(f"{params['mode']} {job}: {state['message']}")
        return state if state["status"] == "succeeded" else None

    return _wait(read, 60 * 60, f"等待 {params['mode']} 生成超时：{job}")


def _probe(client, job):
    """验证真实作品、下载范围、分辨率；视频还需能解码且帧内容发生变化。"""
    result = job["result"]
    route = result["url"]
    ranged = client.get(route, headers={"Range": "bytes=0-15"})
    assert ranged.status_code == 206 and len(ranged.content) == 16
    download = client.get(route, params={"download": "true"})
    download.raise_for_status()
    assert "attachment" in download.headers["content-disposition"]
    path = generation._artifact(generation._directory(job["id"]), job["kind"])
    digest = hashlib.sha256(download.content).hexdigest()
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest()
    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", str(path),
    ], timeout=60, text=True)
    streams = json.loads(probe)["streams"]
    assert len(streams) == 1 and streams[0]["codec_type"] == "video"
    stream = streams[0]
    assert (stream["width"], stream["height"]) == (result["width"], result["height"])
    evidence = {**result, "bytes": len(download.content), "sha256": digest, "codec": stream["codec_name"],
                "gpu": job["gpu"], "id": job["id"]}
    if job["kind"] == "image":
        assert download.headers["content-type"] == "image/png"
        assert stream["codec_name"] == "png"
        assert (stream["width"], stream["height"]) == (512, 512)
    else:
        assert download.headers["content-type"] == "video/mp4"
        assert stream["codec_name"] == "h264" and stream["avg_frame_rate"] == "24/1"
        assert int(stream["nb_read_frames"]) == result["frames"] == 49
        hashes = subprocess.check_output([
            "ffmpeg", "-v", "error", "-threads", "2", "-i", str(path), "-map", "0:v:0",
            "-f", "framemd5", "-",
        ], timeout=60, text=True)
        evidence["unique_decoded_frames"] = len({line.split(",")[-1].strip() for line in hashes.splitlines()
                                                 if line and not line.startswith("#")})
        assert evidence["unique_decoded_frames"] > 1
    print(f"已验收 {job['mode']}：{json.dumps(evidence, ensure_ascii=False)}", flush=True)
    return evidence


def run(wait_assets):
    """按顺序验证文生图、文生视频和图生视频，保留各阶段可重核的证据。"""
    report = settings.data / "generation-acceptance.json"
    evidence = {"created": time.time(), "samples": {}}
    base = f"http://{settings.host}:{settings.port}"
    before = manager.identity(settings.run / "model.json")
    samples = (
        ("text_to_image", "雨后的山间小站，橙色复古列车停在铁轨上，晨光穿过松林，写实电影摄影", "512x512", 404),
        ("text_to_video", "晨光下，带露水的紫色小花在微风中摇曳。微距摄影，镜头向右缓慢平移。", "640x384", 405),
        ("image_to_video", "橙色列车沿轨道缓缓前进，树叶在风中轻摇，镜头缓慢推进，保持车身形状与颜色。", "640x384", 406),
    )
    source = None
    with httpx.Client(base_url=base, timeout=30, trust_env=False) as client:
        assert client.get(PATH).status_code == 401
        client.post("/api/login", json={"password": settings.admin_password}).raise_for_status()
        for mode, prompt, size, seed in samples:
            kind = "image" if mode == "text_to_image" else "video"
            _ready(client, kind, wait_assets)
            params = {"mode": mode, "prompt": prompt, "size": size, "seed": seed}
            if kind == "video":
                params["frames"] = 49
            if mode == "image_to_video":
                params["source_job"] = source
            job = _job(client, params)
            evidence["samples"][mode] = _probe(client, job)
            report.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
            if kind == "image":
                source = job["id"]
    after = manager.identity(settings.run / "model.json")
    evidence["qwen_ready"] = manager.status()["ready"]
    evidence["qwen_pid_unchanged"] = bool(before and after and before.pid == after.pid)
    report.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait-assets", type=int, default=15, help="最多等生成模型就绪多少秒")
    run(parser.parse_args().wait_assets)
