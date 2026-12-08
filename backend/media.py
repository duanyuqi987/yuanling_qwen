"""受限视频抽帧；只接受内联 MP4，不读取用户提供的URL或服务器路径。"""

import base64
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from fastapi import HTTPException
from .settings import settings


def video_frames(data: str, max_seconds=30, count=8):
    """校验MP4体积、时长和画面大小后抽取至多8帧；临时文件在结束时清理。"""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise HTTPException(422, "服务器缺少FFmpeg/ffprobe，视频抽帧不可用")
    try:
        if data.startswith("data:video/mp4;base64,"):
            data = data.split(",", 1)[1]
        raw = base64.b64decode(data, validate=True)
    except (ValueError, TypeError) as error:
        raise HTTPException(422, "视频必须是有效MP4 base64") from error
    if not 12 <= len(raw) <= 10 * 2**20 or raw[4:8] != b"ftyp":
        raise HTTPException(422, "仅接受不超过10MiB的MP4文件")
    with tempfile.TemporaryDirectory(prefix="video-", dir=settings.data) as temp:
        root = Path(temp)
        source = root / "input.mp4"
        source.write_bytes(raw)
        try:
            probe = subprocess.run(["ffprobe", "-v", "error", "-threads", "1", "-f", "mov", "-protocol_whitelist", "file,pipe", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration", "-of", "json", str(source)], capture_output=True, text=True, timeout=5, check=True)
            info = json.loads(probe.stdout)
            duration = float(info["format"]["duration"])
            stream = info["streams"][0]
            if not 0 < duration <= max_seconds or stream["width"] * stream["height"] > 1920 * 1080:
                raise HTTPException(422, f"视频须不超过{max_seconds}秒和1920×1080分辨率")
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1", "-max_pixels", "2073600", "-f", "mov", "-protocol_whitelist", "file,pipe", "-i", str(source),
                            "-map", "0:v:0", "-an", "-sn", "-dn", "-filter_threads", "1", "-t", str(duration), "-vf", f"fps={count / duration:.8f},scale=w=640:h=640:force_original_aspect_ratio=decrease", "-frames:v", str(count), "-threads", "1", str(root / "frame-%02d.jpg")], capture_output=True, timeout=30, check=True)
            frames = sorted(root.glob("frame-*.jpg"))
            if not frames:
                raise ValueError("未解码出视频帧")
            result = [{"type": "text", "text": f"以下是同一视频按时间顺序抽取的{len(frames)}帧，视频时长{duration:.2f}秒，不含音轨。仅根据抽取画面判断，不推断未显示的事件。"}]
            for index, frame in enumerate(frames):
                result.append({"type": "text", "text": f"时间约{index * duration / count:.2f}秒"})
                result.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(frame.read_bytes()).decode()}})
            return result
        except HTTPException:
            raise
        except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as error:
            raise HTTPException(422, "视频探测或解码失败，未向模型发送内容") from error


def normalize_video(payload, config):
    """把合法内联视频转换为带时间说明的图片内容；不声称原生视频理解。"""
    messages = []
    videos = 0
    for message in payload["messages"]:
        content = message.get("content")
        if not isinstance(content, list):
            messages.append(message)
            continue
        parts = []
        for part in content:
            if part.get("type") == "input_video":
                videos += 1
                if videos > 1:
                    raise HTTPException(422, "每次请求仅允许一个短视频")
                parts.extend(video_frames(part["input_video"]["data"], config.video_max_seconds, config.video_frames))
            else:
                parts.append(part)
        messages.append({**message, "content": parts})
    return {**payload, "messages": messages}
