"""验证受限视频抽帧，使用真实合成MP4，不代替模型视觉验收。"""

import base64
import shutil
import subprocess
import pytest
from fastapi import HTTPException
from backend.media import video_frames
from backend.settings import settings

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="测试机器缺少FFmpeg；生产机执行")


def make_video(path, seconds):
    """生成小尺寸纯红MP4，用于时长和抽帧边界测试。"""
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i", f"color=red:s=128x128:r=4:d={seconds}", "-c:v", "mpeg4", "-threads", "1", str(path)], check=True, timeout=10)
    return base64.b64encode(path.read_bytes()).decode()


def test_real_mp4_extracts_at_most_eight_frames(tmp_path, monkeypatch):
    """抽帧结果有明确时间说明、有效JPEG，不保留输入临时文件。"""
    monkeypatch.setattr(settings, "data", tmp_path)
    data = make_video(tmp_path / "fixture.mp4", 2)
    result = video_frames(data)
    images = [p for p in result if p["type"] == "image_url"]
    assert 1 <= len(images) <= 8
    assert "不含音轨" in result[0]["text"]
    assert all(base64.b64decode(i["image_url"]["url"].split(",")[1]).startswith(b"\xff\xd8") for i in images)
    assert not list(tmp_path.glob("video-*"))


def test_overlong_video_rejected_before_inference(tmp_path, monkeypatch):
    """真实超过时长的视频被拒绝，不送入模型。"""
    monkeypatch.setattr(settings, "data", tmp_path)
    data = make_video(tmp_path / "long.mp4", 31)
    with pytest.raises(HTTPException, match="不超过"):
        video_frames(data)


def test_invalid_base64_is_rejected(tmp_path, monkeypatch):
    """非法编码与任意路径不能当作视频。"""
    monkeypatch.setattr(settings, "data", tmp_path)
    with pytest.raises(HTTPException):
        video_frames("file:///etc/passwd")


def test_dual_track_uses_the_probed_first_track(tmp_path, monkeypatch):
    """第二轨分辨率更大时也必须只解码已审计的第一轨，防止自动选择绕过。"""
    monkeypatch.setattr(settings, "data", tmp_path)
    path = tmp_path / "dual.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i", "color=red:s=128x128:r=2:d=1", "-f", "lavfi", "-i", "color=blue:s=2048x2048:r=2:d=1", "-map", "0:v", "-map", "1:v", "-c:v", "mpeg4", "-threads", "1", str(path)], check=True, timeout=10)
    parts = video_frames(base64.b64encode(path.read_bytes()).decode())
    first = next(p for p in parts if p["type"] == "image_url")
    jpeg = base64.b64decode(first["image_url"]["url"].split(",")[1])
    pixel = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1", "-i", "pipe:0", "-filter_threads", "1", "-vf", "scale=1:1", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"], input=jpeg, capture_output=True, check=True, timeout=5).stdout
    assert pixel[0] > 200 and pixel[1] < 30 and pixel[2] < 30
