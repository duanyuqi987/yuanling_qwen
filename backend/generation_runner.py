"""隔离生成进程。读取受控作业参数，产生 PNG 或浏览器可播的 H.264 MP4。"""

import json
import logging
import signal
import subprocess
import sys
import time
from functools import partial
from importlib.machinery import ModuleSpec
from importlib.util import module_from_spec
from pathlib import Path
from types import SimpleNamespace

PROJECT = Path(__file__).resolve().parents[1]


class JobError(Exception):
    """可显示给管理台用户的生成失败。"""


def _write_json(path, data):
    """使用原子替换，调度器不会读到尚未写完的状态文件。"""
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def _progress(root, stage, completed=None, total=None):
    """反馈模型实际执行的阶段和采样步数。"""
    _write_json(root / "progress.json", {"stage": stage, "completed": completed, "total": total})


def _image(root, weights, params, width, height, torch):
    """从固定 Z-Image-Turbo 权重本地生图；模型按部件在 CPU 和 GPU 之间搬运。"""
    from diffusers import ZImagePipeline

    pipe = ZImagePipeline.from_pretrained(
        str(weights), torch_dtype=torch.bfloat16, low_cpu_mem_usage=True,
        local_files_only=True,
    )
    pipe.enable_model_cpu_offload()
    steps = 9

    def on_step(_pipeline, step, _timestep, callback_data):
        """报告完成的去噪步；保留上游要求的回调数据。"""
        _progress(root, "sampling", min(step + 1, steps - 1), steps - 1)
        return callback_data

    _progress(root, "sampling", 0, steps - 1)
    result = pipe(
        prompt=params["prompt"], width=width, height=height, num_inference_steps=steps,
        guidance_scale=0, generator=torch.Generator("cuda").manual_seed(params["seed"]),
        callback_on_step_end=on_step,
    ).images[0]
    _progress(root, "encoding")
    temp = root / ".render.png"
    result.save(temp, format="PNG")
    temp.replace(root / "result.png")
    return {"width": result.width, "height": result.height, "frames": None, "fps": None, "format": "png"}


def _reference(path, size):
    """完整解码一张有界图片，按选定视频比例居中裁切。"""
    if not path:
        return None
    from PIL import Image, ImageOps

    try:
        with Image.open(path, formats=("PNG", "JPEG", "WEBP")) as source:
            if source.width * source.height > 4096**2:
                raise JobError("参考图像素过多，最大支持 1677 万像素。")
            return ImageOps.fit(ImageOps.exif_transpose(source).convert("RGB"), size, Image.Resampling.LANCZOS)
    except (OSError, Image.DecompressionBombError) as error:
        raise JobError("参考图无法解码，请更换 PNG、JPEG 或 WebP。") from error


def wan_components():
    """加载固定的 TI2V 模块，避免 Wan 包入口导入无关的音频和动画工具。"""
    package = module_from_spec(ModuleSpec("wan", loader=None, is_package=True))
    package.__path__.append(str(PROJECT / "runtime/wan2.2/wan"))
    sys.modules.setdefault("wan", package)
    from wan import textimage2video
    from wan.configs import WAN_CONFIGS
    from wan.modules import t5
    return textimage2video, WAN_CONFIGS, t5


def _wan_engine(root, weights, torch):
    """使用 Wan 官方 TI2V 实现，按 BF16 和映射加载减小 CPU 内存峰值。"""
    textimage2video, configs, t5 = wan_components()

    class MappedT5(t5.T5EncoderModel):
        """复用 Wan 的 T5 结构和推理接口；加载时避免初始化和复制一份完整权重。"""

        def __init__(self, text_len, dtype, device, checkpoint_path, tokenizer_path, shard_fn=None):
            if shard_fn is not None:
                raise ValueError("本地生成仅支持单卡")
            self.model = t5.umt5_xxl(encoder_only=True, dtype=dtype, device="meta")
            state = torch.load(checkpoint_path, map_location="cpu", weights_only=True, mmap=True)
            self.model.load_state_dict(state, assign=True)
            self.model.to(device=device, dtype=dtype).eval().requires_grad_(False)
            self.tokenizer = t5.HuggingfaceTokenizer(name=tokenizer_path, seq_len=text_len, clean="whitespace")

    # 将加载方式限制在当前 TI2V 进程，保持上游采样实现和分词器行为。
    textimage2video.T5EncoderModel = MappedT5
    textimage2video.WanModel = SimpleNamespace(from_pretrained=partial(
        textimage2video.WanModel.from_pretrained, torch_dtype=torch.bfloat16,
        low_cpu_mem_usage=True, local_files_only=True,
    ))

    def track(timesteps):
        """以 Wan 的真实去噪迭代更新前端进度。"""
        total = len(timesteps)
        _progress(root, "sampling", 0, total)
        for index, step in enumerate(timesteps, 1):
            yield step
            _progress(root, "sampling", index, total)

    textimage2video.tqdm = track
    return textimage2video.WanTI2V(
        configs["ti2v-5B"], str(weights), device_id=0, t5_cpu=True,
        init_on_cpu=True, convert_model_dtype=True,
    )


def _encode_video(clip, root, fps, output_size=None):
    """逐帧编码，按需居中补边，返回实际发布的 MP4 尺寸。"""
    _, frames, height, width = clip.shape
    output_width, output_height = output_size or (width, height)
    temp = root / ".render.mp4"
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size", f"{width}x{height}",
        "-framerate", str(fps), "-i", "pipe:0", "-an", "-threads", "2",
    ]
    if output_size is not None and output_size != (width, height):
        if output_width < width or output_height < height:
            raise JobError("模型输出大于目标尺寸，无法补边封装。")
        command += ["-vf", f"pad={output_width}:{output_height}:(ow-iw)/2:(oh-ih)/2"]
    command += [
        "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(temp),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for frame in clip.unbind(dim=1):
            rgb = frame.float().mul(127.5).add(127.5).clamp(0, 255).byte().permute(1, 2, 0).contiguous()
            encoder.stdin.write(rgb.cpu().numpy().tobytes())
        encoder.stdin.close()
        if encoder.wait(timeout=60):
            raise JobError("FFmpeg 编码失败，请查看生成日志。")
    temp.replace(root / "result.mp4")
    return {"width": output_width, "height": output_height, "frames": frames, "fps": fps, "format": "mp4"}


def _video(root, weights, params, width, height, torch):
    """生成文本或图片条件的视频，使用同一 TI2V 权重和 24 FPS 输出。"""
    # Wan 使用 32 像素对齐的原生画面，标准 720p 由编码器补齐高度。
    output_size = (width, height) if (width, height) == (1280, 720) else None
    model_height = 704 if output_size else height
    reference = _reference(params["reference"], (width, model_height))
    pipe = _wan_engine(root, weights, torch)
    steps = 30 if width * model_height < 1280 * 704 else 50
    clip = pipe.generate(
        params["prompt"], img=reference, size=(width, model_height), max_area=width * model_height,
        frame_num=params["frames"], shift=pipe.config.sample_shift,
        sample_solver="unipc", sampling_steps=steps, guide_scale=pipe.config.sample_guide_scale,
        seed=params["seed"], offload_model=True,
    )
    if clip is None or clip.shape[1] != params["frames"]:
        raise JobError("视频生成未返回完整帧序列。")
    _progress(root, "encoding")
    return _encode_video(clip, root, pipe.config.sample_fps, output_size)


def main():
    """在一个已选显卡上执行一个作业；保留真实耗时和 PyTorch 峰值。"""
    import torch

    root, weights = map(Path, sys.argv[1:])
    params = json.loads((root / "params.json").read_text(encoding="utf-8"))
    signal.alarm(45 * 60)
    started = time.monotonic()
    try:
        _progress(root, "loading")
        if not torch.cuda.is_available():
            raise JobError("所选显卡当前不可用。")
        torch.set_num_threads(4)
        torch.set_num_interop_threads(2)
        torch.cuda.set_device(0)
        torch.cuda.reset_peak_memory_stats()
        width, height = map(int, params["size"].split("x"))
        renderer = _image if params["mode"] == "text_to_image" else _video
        with torch.inference_mode():
            output = renderer(root, weights, params, width, height, torch)
        output["elapsed_seconds"] = round(time.monotonic() - started, 2)
        output["gpu_peak_allocated_bytes"] = torch.cuda.max_memory_allocated()
        _write_json(root / "result.json", {"output": output})
        print(f"生成完成 {json.dumps(output, ensure_ascii=False)}", flush=True)
    except Exception as error:
        logging.exception("生成失败")
        if isinstance(error, JobError):
            message = str(error)
        elif isinstance(error, torch.cuda.OutOfMemoryError):
            message = "显存不足，请尝试降低分辨率或缩短视频。"
        else:
            message = "模型生成失败，可在运行日志查看原因。"
        _write_json(root / "result.json", {"error": message})
        raise


if __name__ == "__main__":
    main()
