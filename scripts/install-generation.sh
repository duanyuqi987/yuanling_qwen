#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/common.sh"

mkdir -p runtime
run_dir="$("$PYTHON" -c 'from backend.settings import settings; print(settings.run)')"
exec 9>"$run_dir/generation-install.lock"
flock -n 9
"$PYTHON" - <<'PY'
from backend import manager
with manager.operation_lock():
    if manager.active("generation"):
        raise SystemExit("请等待执行中的生成任务结束，再更新生成环境")
PY
venv="$PROJECT_ROOT/runtime/generation-venv"
wan="$PROJECT_ROOT/runtime/wan2.2"
revision="$("$PYTHON" -c 'import json; print(json.load(open("docs/generation-runtime.json"))["revision"])')"
flash_file="$("$PYTHON" -c 'import json; print(json.load(open("docs/generation-runtime.json"))["flash_attention"]["file"])')"
flash_digest="$("$PYTHON" -c 'import json; print(json.load(open("docs/generation-runtime.json"))["flash_attention"]["sha256"])')"
flash_version="$("$PYTHON" -c 'import json; print(json.load(open("docs/generation-runtime.json"))["flash_attention"]["version"])')"
torch_file="$("$PYTHON" -c 'import json; print(json.load(open("docs/generation-runtime.json"))["torch"]["file"])')"
torch_url="$("$PYTHON" -c 'import json; print(json.load(open("docs/generation-runtime.json"))["torch"]["url"])')"
torch_digest="$("$PYTHON" -c 'import json; print(json.load(open("docs/generation-runtime.json"))["torch"]["sha256"])')"
for kind in image video; do
  if [[ -f "$venv/$kind.ready" ]]; then
    mv -T -- "$venv/$kind.ready" "$venv/$kind.previous-ready"
  fi
done

cuda_source="${GENERATION_CUDA_SOURCE:-}"
if [[ -n "$cuda_source" ]]; then
  "$cuda_source/bin/python" -m venv "$venv"
  # 从同一用户的现有环境复制已安装的 CUDA 软件包，不改动来源环境。
  "$cuda_source/bin/python" - "$venv" <<'PY'
import shutil
import sys
from importlib import metadata
from pathlib import Path

prefix = Path(sys.prefix).resolve()
site = Path(sys.argv[1]) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
expected = {"torch": "2.8.0+cu128", "torchvision": "0.23.0+cu128", "flash-attn": "2.8.3", "triton": "3.4.0"}
for name, version in expected.items():
    if metadata.version(name) != version:
        raise SystemExit(f"{name} 版本与部署锁定值不匹配")
packages = [metadata.distribution(name) for name in expected]
packages += [dist for dist in metadata.distributions() if dist.metadata["Name"].lower().startswith("nvidia-")]
for name in ("accelerate", "certifi", "charset-normalizer", "einops", "filelock", "fsspec",
             "hf-xet", "huggingface-hub", "idna", "jinja2", "markupsafe", "mpmath", "networkx",
             "packaging", "pillow", "psutil", "pyyaml", "regex", "requests", "safetensors",
             "setuptools", "sympy", "tokenizers", "tqdm", "transformers", "typing-extensions", "urllib3"):
    try:
        packages.append(metadata.distribution(name))
    except metadata.PackageNotFoundError:
        pass
for dist in packages:
    for item in dist.files:
        if item.is_absolute() or ".." in item.parts or item.suffix == ".pyc":
            continue
        source = Path(dist.locate_file(item)).resolve()
        if not source.is_relative_to(prefix) or not source.is_file():
            continue
        target = site / item
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or (target.stat().st_size, target.stat().st_mtime_ns) != (
            source.stat().st_size, source.stat().st_mtime_ns,
        ):
            shutil.copy2(source, target, follow_symlinks=True)
    print(f"已复制 {dist.metadata['Name']} {dist.version}", flush=True)
PY
else
  python3 -m venv "$venv"
fi
py="$venv/bin/python"
export PIP_CONFIG_FILE=/dev/null PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
pip=("$py" -m pip install --index-url "${GENERATION_PIP_INDEX:-https://pypi.org/simple}" --timeout 120 --retries 6)
if [[ -n "${GENERATION_WHEELHOUSE:-}" ]]; then
  pip+=("--no-index" "--find-links=$GENERATION_WHEELHOUSE")
fi
"${pip[@]}" pip==25.3

# 已锁定文件先续传到项目暂存路径，通过摘要校验后才供 pip 使用。
fetch_wheel() {
  local url="$1" digest="$2" output="$3" tools="$PROJECT_ROOT/runtime/download-tools"
  if printf '%s  %s\n' "$digest" "$output" | sha256sum --check --status; then
    return
  fi
  if [[ -x "$tools/usr/bin/aria2c" ]]; then
    LD_LIBRARY_PATH="$tools/usr/lib/x86_64-linux-gnu" "$tools/usr/bin/aria2c" --no-conf=true \
      --continue=true --check-integrity=true --file-allocation=none --auto-file-renaming=false \
      --max-tries=8 --retry-wait=3 --split=8 --max-connection-per-server=8 \
      --dir="$(dirname -- "$output")" --out="$(basename -- "$output").part" \
      --checksum="sha-256=$digest" "$url"
  else
    curl --fail --location --retry 5 --connect-timeout 15 --max-time 1200 --continue-at - \
      --output "$output.part" "$url"
  fi
  printf '%s  %s\n' "$digest" "$output.part" | sha256sum --check
  mv -T -- "$output.part" "$output"
}

if [[ -z "$cuda_source" ]]; then
  fetch_wheel "$torch_url" "$torch_digest" "$PROJECT_ROOT/runtime/$torch_file"
  torch_packages=("$PROJECT_ROOT/runtime/$torch_file" torchvision==0.23.0)
else
  # 根据已复制 wheel 的元数据补齐纯 Python 依赖，保留 CUDA 二进制版本。
  torch_packages=('torch==2.8.0+cu128' 'torchvision==0.23.0+cu128' 'triton==3.4.0')
fi
"${pip[@]}" --resume-retries 10 "${torch_packages[@]}" -r backend/generation-requirements.txt

"$py" -c 'import torch; from diffusers import ZImagePipeline; assert torch.version.cuda == "12.8"; print("ZImagePipeline", torch.__version__, torch.version.cuda)'
touch "$venv/image.ready"

if [[ -z "$cuda_source" ]]; then
  wheel="$PROJECT_ROOT/runtime/$flash_file"
  fetch_wheel "https://github.com/Dao-AILab/flash-attention/releases/download/v$flash_version/${flash_file/+/%2B}" "$flash_digest" "$wheel"
  "${pip[@]}" --no-deps "$wheel"
fi

wan_source="$wan"
if [[ ! -d "$wan" ]]; then
  archive="$PROJECT_ROOT/runtime/wan2.2-$revision.tar.gz"
  if [[ ! -f "$archive" ]]; then
    curl --fail --location --retry 5 --connect-timeout 15 --max-time 180 \
      "https://codeload.github.com/Wan-Video/Wan2.2/tar.gz/$revision" --output "$archive.part"
    mv -T -- "$archive.part" "$archive"
  fi
  wan_source="$(mktemp -d "$PROJECT_ROOT/runtime/wan2.2-stage.XXXXXX")"
  tar -xzf "$archive" -C "$wan_source" --strip-components=1 --no-same-owner \
    "Wan2.2-$revision/wan" "Wan2.2-$revision/LICENSE"
fi
"$PYTHON" - "$wan_source" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
lock = json.loads(Path("docs/generation-runtime.json").read_bytes())
for entry in lock["files"]:
    path = root / entry["path"]
    data = path.read_bytes()
    digest = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    if digest != entry["git_blob"]:
        raise SystemExit(f"Wan 源码摘要不匹配：{entry['path']}")
print(f"Wan2.2：已校验 {len(lock['files'])} 个文件 @ {lock['revision']}")
PY
if [[ "$wan_source" != "$wan" ]]; then
  mv -T -- "$wan_source" "$wan"
fi

# 上游 T5 在定义时读取当前设备；这里只检验真实 TI2V 导入，CUDA 验证由实际任务完成。
"$py" - <<'PY'
from unittest.mock import patch
import flash_attn
from backend.generation_runner import wan_components

with patch("torch.cuda.current_device", return_value=0):
    engine, configs, _ = wan_components()
    assert configs["ti2v-5B"].sample_fps == 24
print("WanTI2V", engine.WanTI2V.__name__, "FlashAttention", flash_attn.__version__)
PY
command -v ffmpeg >/dev/null
command -v ffprobe >/dev/null
"$py" -m pip check
touch "$venv/video.ready"
echo '图片和视频生成运行时已安装。'
