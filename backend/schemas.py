"""模型配置白名单；不支持的能力不能通过配置伪装成可用。"""

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ModelConfig(BaseModel):
    """验证单个 Qwen4 GGUF 配置；路径最终由 Settings 再做根目录检查。"""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="Qwen4 · 35B A3B", min_length=1, max_length=80)
    model_id: Literal["unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M"] = "unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M"
    model_path: str = "qwen4/UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf"
    backend: Literal["llama.cpp"] = "llama.cpp"
    quantization: Literal["UD-Q4_K_M"] = "UD-Q4_K_M"
    port: int = Field(default=8004, ge=1024, le=65535)
    context_length: int = Field(default=32768, ge=1024, le=1048576)
    max_output: int = Field(default=2048, ge=1, le=32768)
    batch_size: int = Field(default=512, ge=32, le=2048)
    parallel: Literal[1] = 1
    gpu_layers: int = Field(default=99, ge=0, le=99)
    gpu_device: int = Field(default=2, ge=0, le=15)
    threads: int = Field(default=8, ge=1, le=32)
    temperature: float = Field(default=1.0, ge=0, le=2)
    top_p: float = Field(default=0.95, gt=0, le=1)
    top_k: int = Field(default=20, ge=0, le=200)
    presence_penalty: float = Field(default=0.0, ge=-2, le=2)
    reasoning_effort: Literal["none", "low", "high", "xhigh"] = "high"
    kv_cache: Literal["f16"] = "f16"
    enable_vision: bool = False
    enable_mtp: bool = False
    auto_start: bool = False
    video_max_seconds: int = Field(default=30, ge=1, le=30)
    video_frames: int = Field(default=8, ge=1, le=8)

    @field_validator("model_path")
    @classmethod
    def safe_path(cls, value):
        """拒绝空字节、反斜线和父目录；只接受 GGUF 文件路径。"""
        if "\x00" in value or "\\" in value or ".." in value.split("/") or not value.endswith(".gguf") or value.startswith("/"):
            raise ValueError("模型路径无效")
        return value


class Login(BaseModel):
    """限制登录输入长度，避免无界认证负载。"""

    password: str = Field(min_length=1, max_length=256)


class Confirmation(BaseModel):
    """危险操作必须由调用端明确确认。"""

    confirm: Literal[True]


class StartRequest(BaseModel):
    """大上下文首次启动需显式标记为验证试验。"""

    context_trial: bool = False
