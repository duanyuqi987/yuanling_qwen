"""环境设置；凭据不会进入管理 API 的公开配置。"""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT / ".env")


class Settings:
    """读取路径、监听和凭据；初始化只创建项目自身的数据目录。"""

    def __init__(self):
        self.data = Path(os.getenv("DATA_ROOT", str(PROJECT / "data"))).resolve()
        self.models = Path(os.getenv("MODEL_ROOT", str(PROJECT / "models"))).resolve()
        self.logs = Path(os.getenv("LOG_ROOT", str(PROJECT / "logs"))).resolve()
        self.run = Path(os.getenv("RUN_ROOT", str(PROJECT / "run"))).resolve()
        self.host = os.getenv("MANAGER_HOST", "127.0.0.1")
        self.port = int(os.getenv("MANAGER_PORT", "8003"))
        self.admin_password = os.getenv("ADMIN_PASSWORD", "")
        self.admin_password_min_length = max(10, int(os.getenv("ADMIN_PASSWORD_MIN_LENGTH", "12")))
        self.api_key = os.getenv("API_KEY", "")
        self.llama = Path(os.getenv("LLAMA_SERVER", str(PROJECT / "runtime/llama.cpp/build/bin/llama-server"))).resolve()
        self.reserve = float(os.getenv("SYSTEM_RESERVE_GIB", "8")) * 2**30
        self.gpu_reserve = float(os.getenv("GPU_RESERVE_GIB", "3")) * 2**30
        self.max_body = int(os.getenv("MAX_REQUEST_BYTES", "16777216"))
        for path in (self.data, self.models, self.logs, self.run):
            path.mkdir(parents=True, exist_ok=True)

    def credentials_valid(self) -> bool:
        """统一检查网关启动所需的管理密码和推理密钥长度。"""
        return len(self.admin_password) >= self.admin_password_min_length and len(self.api_key) >= 24

    def model_path(self, value: str) -> Path:
        """把模型相对路径解析到模型根目录；拒绝绝对路径和符号链接逃逸。"""
        raw = Path(value)
        target = (self.models / raw).resolve()
        if raw.is_absolute() or target == self.models or not target.is_relative_to(self.models):
            raise ValueError("模型路径必须是模型根目录内的相对路径")
        return target


settings = Settings()
