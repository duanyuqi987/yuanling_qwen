# 元灵工作站部署与迁移手册

同一版本在另一台工作站复现时，锁定项目 Git 提交、前端静态资源、两个 Python 环境、推理运行库、三组已校验权重和业务数据。推荐从 166 导出运行包，并在新的 Ubuntu NVIDIA 工作站恢复。下面也给出按锁文件重新安装的路径。

## 1. 目标机器与版本基线

| 项目 | 166 已运行基线和目标要求 |
| --- | --- |
| 系统与账户 | Ubuntu 22.04.5 LTS，Linux x86_64，普通用户 `ps`。原样迁移使用 `/home/ps/yuanling_qwen`。 |
| NVIDIA | 166 报告 4 张 RTX 4090，每张约 48 GiB，驱动 595.80。llama.cpp 原二进制面向 SM89，链接 CUDA 13.2 的运行库。生成侧使用 PyTorch 2.8.0+cu128 和 FlashAttention 2.8.3。 |
| Python | 管理台 `.venv` 使用系统 Python 3.10.12。实际生成环境使用 Python 3.12.13，其基础解释器在 `/home/ps/anaconda3/envs/lanyue-vla-inference`。本手册只导出该解释器和它的基础依赖。 |
| 前端与媒体 | 166 的 Node.js 24.22.3、npm 12.2.3；直接恢复 `frontend/dist` 时可直接服务页面。生成与验收使用 FFmpeg、ffprobe，现机为 4.4.2，需有 libx264。 |
| 模型与显卡 | Qwen4 默认使用 32768 上下文、GPU 2 和端口 8004。生成队列避开配置中的 Qwen4 显卡，高清档需要另一张至少有 27 GiB 空闲显存的卡。不同卡号先映射再启动。 |
| 磁盘 | 166 的模型约 97 GiB，当前生成运行环境约 7.7 GiB。建议目标至少留 150 GiB，若传输包和解包结果同盘，建议留 240 GiB，再加业务数据所占空间。 |

准备 Bash、Python 3.10、Git、OpenSSH、tar、sha256sum、rsync、FFmpeg 和可用的 NVIDIA 驱动。运行包复用路线需要提供当前 llama.cpp 所需的 CUDA 13.2 动态库与 CPU 指令集条件。目标安装系统组件由该工作站管理员处理。快速检查如下。

```bash
uname -sm
cat /etc/os-release | head -n 7
id -un
python3.10 --version
nvidia-smi --query-gpu=index,name,memory.total,memory.free,driver_version --format=csv
ffmpeg -hide_banner -encoders 2>/dev/null | awk '$2 == "libx264" {print}'
df -h "$HOME"
```

跨 GPU 架构时走重建路线。复用目标上可启动的运行库，模型和已生成媒体仍可按原文件校验。GPU 算子与硬件环境变化时，复跑生成以功能和画面验收为准。 [NVIDIA CUDA 兼容性说明](https://docs.nvidia.com/deploy/cuda-compatibility/minor-version-compatibility.html)

## 2. 方案 A · 原样迁移已运行实例

### 2.1 从 Git 取得源码包

在作者的 Windows 项目目录执行下面命令。先将准备迁移的提交推送到团队可访问的分支。选 Git 提交里的发布文件，保证源码版本可追溯。

```powershell
Set-Location -LiteralPath 'D:\ProgramWork\yuanling_qwen'
$ylRelease = (git rev-parse --verify HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $ylRelease -notmatch '^[0-9a-f]{40}$') { throw '无法锁定 Git 提交' }
$ylSource = Join-Path $env:USERPROFILE ("yuanling-source-" + $ylRelease.Substring(0, 12))
New-Item -ItemType Directory -Path $ylSource -ErrorAction Stop | Out-Null
git archive --format=tar --output (Join-Path $ylSource 'source.tar') $ylRelease
if ($LASTEXITCODE -ne 0) { throw '源码归档失败' }
Set-Content -LiteralPath (Join-Path $ylSource 'RELEASE') -Value $ylRelease -Encoding ascii
$ylSha = (Get-FileHash -LiteralPath (Join-Path $ylSource 'source.tar') -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath (Join-Path $ylSource 'source.tar.sha256') -Value "$ylSha  source.tar" -Encoding ascii
Write-Output $ylSource
```

166 是已有部署目录。出包前将服务器的程序和前端构建同步至所选版本，并核对源码或部署发布记录。代码包含 [模型权重锁](model-manifest.json)、[图片与视频权重锁](generation-manifest.json) 和 [Wan 源码与运行时锁](generation-runtime.json)。

### 2.2 导出 166 运行包

以下命令由源机的 `ps` 执行，整段使用同一 Bash 会话。先暂停新任务提交，等到正在运行的生成、下载和校验都结束。到确认的停机窗口时，停止本项目网关和模型。这一步影响 166 上该项目的对话和管理台访问。

```bash
set -euo pipefail
umask 077
yl_src="$HOME/yuanling_qwen"
cd "$yl_src"
.venv/bin/python - <<'PY'
from backend import manager, store
if manager.active("generation") or manager.active("download"):
    raise SystemExit("仍有生成、下载或校验任务")
with store.db() as db:
    active = db.execute("SELECT COUNT(*) FROM generation_jobs WHERE status IN ('queued','running','cancelling')").fetchone()[0]
    if active:
        raise SystemExit(f"仍有 {active} 个未结束的生成任务")
PY
if systemctl --user is-active --quiet yuanling-qwen.service; then
    systemctl --user stop yuanling-qwen.service
else
    bash scripts/stop-server.sh
fi
.venv/bin/python - <<'PY'
from backend import manager, store
assert all(not manager.active(kind) for kind in ("manager", "model", "generation", "download"))
with store.db() as db:
    assert db.execute("SELECT COUNT(*) FROM generation_jobs WHERE status IN ('queued','running','cancelling')").fetchone()[0] == 0
PY

yl_bundle="$(mktemp -d "$HOME/yuanling-runtime.XXXXXX")"
yl_base="$(runtime/generation-venv/bin/python -c 'import sys; print(sys.base_prefix)')"
printf '%s\n' "$yl_src" > "$yl_bundle/project-prefix.txt"
(
    uname -sm
    head -n 7 /etc/os-release
    .venv/bin/python --version
    runtime/generation-venv/bin/python --version
    nvidia-smi --query-gpu=index,name,memory.total,driver_version --format=csv
    ffmpeg -version | sed -n '1p'
    /usr/local/cuda/bin/nvcc --version
) > "$yl_bundle/system.txt"

.venv/bin/python - "$yl_base" "$yl_bundle" <<'PY'
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

base = Path(sys.argv[1])
bundle = Path(sys.argv[2])
records = {}
for path in (base / "conda-meta").glob("*.json"):
    record = json.loads(path.read_text())
    if "name" in record:
        records[record["name"]] = record
seen = {}
pending = ["python"]
while pending:
    name = pending.pop()
    if name in seen or name.startswith("__"):
        continue
    record = records[name]
    url = urlsplit(record["url"])
    digest = record["sha256"]
    path = url.path
    if (url.scheme != "https" or url.hostname != "conda.anaconda.org"
        or not path.startswith("/conda-forge/")
        or url.username or url.password or url.query or url.fragment
        or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise RuntimeError(f"基础解释器包来源或摘要需人工核对：{name}")
    seen[name] = record
    pending.extend(spec.split()[0] for spec in record["depends"])
lines = ["@EXPLICIT"] + [f'{record["url"]}#{record["sha256"]}' for _, record in sorted(seen.items())]
(bundle / "python-base.explicit").write_text("\n".join(lines) + "\n", encoding="utf-8")
(bundle / "python-base-prefix.txt").write_text(str(base) + "\n", encoding="utf-8")
print(f"锁定 {len(seen)} 个基础解释器包")

relative = set()
for record in seen.values():
    for name in record["files"]:
        part = Path(name)
        if part.is_absolute() or ".." in part.parts:
            raise RuntimeError(f"非法 Python 包路径：{name}")
        source = base / part
        if not source.exists() or not source.resolve().is_relative_to(base):
            raise RuntimeError(f"解释器包文件缺失或指向目录之外：{name}")
        relative.add(name)
        if source.is_symlink():
            relative.add(source.resolve().relative_to(base).as_posix())
(bundle / "python-base.files0").write_bytes(b"".join(name.encode("utf-8") + b"\0" for name in sorted(relative)))
print(f"文件数 {len(relative)}")
PY

tar -C "$yl_base" --null --no-recursion \
    -cf "$yl_bundle/python-base.tar" -T "$yl_bundle/python-base.files0"

.venv/bin/python - "$yl_bundle/manager.sqlite3" <<'PY'
import sqlite3
import sys
from pathlib import Path
from backend.settings import settings

dst = Path(sys.argv[1])
assert not dst.exists(), dst
src_uri = (settings.data / "manager.sqlite3").as_uri() + "?mode=ro"
source = sqlite3.connect(src_uri, uri=True)
copy = sqlite3.connect(dst)
try:
    source.backup(copy)
    copy.execute("DELETE FROM sessions")
    copy.commit()
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
finally:
    copy.close()
    source.close()
PY

tar -C "$yl_src" -cf "$yl_bundle/payload.tar" \
    --exclude='data/manager.sqlite3*' \
    --exclude='data/inference-cache' \
    --exclude='*/.cache' --exclude='*.part' --exclude='*.incomplete' --exclude='*.aria2' \
    .venv frontend/dist runtime/generation-venv runtime/wan2.2 \
    runtime/llama.cpp/build/bin models data

sha256sum .venv/bin/python frontend/dist/index.html \
    runtime/generation-venv/bin/python runtime/llama.cpp/build/bin/llama-server \
    > "$yl_bundle/components.sha256"
(
    cd "$yl_bundle"
    sha256sum project-prefix.txt system.txt python-base-prefix.txt python-base.explicit \
        python-base.tar manager.sqlite3 payload.tar components.sha256 > SHA256SUMS
)
printf '运行包目录 %s\n' "$yl_bundle"
```

数据库副本包含模型配置、生成记录与历史指标，目标机重新登录。`data/short-drama/` 和 `data/generation/` 中的参考图及成品一起恢复。`.env`、旧 PID、运行锁和系统服务配置通过各自的目标机配置步骤处理。Python 小包保留基础解释器文件和相对链接，锁文件也支持日后用 Conda 显式创建同平台基础环境。 [Conda 显式规格文档](https://docs.conda.io/projects/conda/en/latest/user-guide/tasks/manage-environments.html#explicit-spec-files)

确认源机已经出包后，可按 2.4 的启动顺序恢复源服务。源、目标并行验收期间，后续写入归属一台机器，到正式切换时再处理增量。

### 2.3 传输与恢复

通过受控 SSH 或加密磁盘，将两个归档目录分别复制到目标机。百 GiB 运行包可用 `rsync -a --partial --info=progress2` 断点续传。下面脚本从操作者输入接收两个真实目录。目标项目目录必须是新目录，避免覆盖在用工作站。基础 Python 路径已被其他工作占用时先核对 SHA-256 和环境版本，保持已有环境可用。

```bash
set -euo pipefail
umask 077
read -r -p '源码包目录: ' yl_code
read -r -p '运行包目录: ' yl_bundle
yl_code="$(realpath "$yl_code")"
yl_bundle="$(realpath "$yl_bundle")"
sed 's/\r$//' "$yl_code/source.tar.sha256" | (cd "$yl_code" && sha256sum -c -)
(cd "$yl_bundle" && sha256sum -c SHA256SUMS)
yl_root="$(<"$yl_bundle/project-prefix.txt")"
yl_base="$(<"$yl_bundle/python-base-prefix.txt")"
test "$yl_root" = "$HOME/yuanling_qwen"
case "$yl_base" in "$HOME"/*) ;; *) printf '基础解释器路径需复核\n' >&2; exit 1;; esac
test ! -e "$yl_root" && test ! -e "$yl_base"

mkdir -m 700 -p "$yl_base"
tar --no-same-owner -xf "$yl_bundle/python-base.tar" -C "$yl_base"
mkdir -m 700 "$yl_root"
tar --no-same-owner -xf "$yl_code/source.tar" -C "$yl_root"
tar --no-same-owner -xf "$yl_bundle/payload.tar" -C "$yl_root"
install -m 600 "$yl_bundle/manager.sqlite3" "$yl_root/data/manager.sqlite3"
sed 's/\r$//' "$yl_code/RELEASE" > "$yl_root/.release"
cd "$yl_root"
sha256sum -c "$yl_bundle/components.sha256"

runtime/generation-venv/bin/python - <<'PY'
import flash_attn
import torch
from diffusers import ZImagePipeline
assert torch.__version__ == "2.8.0+cu128"
assert torch.version.cuda == "12.8"
assert torch.cuda.is_available()
assert flash_attn.__version__ == "2.8.3"
print(ZImagePipeline.__name__, torch.cuda.device_count())
PY
ldd runtime/llama.cpp/build/bin/llama-server | tee /dev/stderr \
    | awk '/not found/{missing=1} END{exit missing}'
runtime/llama.cpp/build/bin/llama-server --version
```

任一材料无法校验时，用解包前的传输包和原机核对。源码包与运行包的基线必须对应同一个部署批次。配置文件由目标机按下一节生成。

### 2.4 配置和启动

以下命令默认监听目标机回环地址，管理员使用 SSH 转发访问。若目标网络确实要开启局域网访问，先在 `.env` 中改为目标机自己持有的监听地址，再从该地址验证。对话后端继续使用本机 8004。

```bash
set -euo pipefail
cd "$HOME/yuanling_qwen"
.venv/bin/python -m backend.cli provision
sed -i 's/^MANAGER_PORT=.*/MANAGER_PORT=8088/' .env
chmod 600 .env
bash scripts/verify-model.sh
bash scripts/status.sh
.venv/bin/python -m backend.generation_assets --verify all
```

Qwen4 校验是后台作业。查看 `logs/download.log`，确认 `bash scripts/status.sh` 的模型 `verified` 为 `true`，再启动。图片和视频两个模型校验命令须正常退出。对不同显卡布局，在启动模型之前通过配置页或下面的受控命令修改 GPU 编号。保留另一张有余量的卡给生成工作。

```bash
cd "$HOME/yuanling_qwen"
bash scripts/start-server.sh
curl --fail --show-error --silent --retry 20 --retry-delay 1 --retry-connrefused http://127.0.0.1:8088/health
nvidia-smi --query-gpu=index,name,memory.free --format=csv
read -r -p '用于 Qwen4 的 GPU 编号: ' yl_qwen_gpu
.venv/bin/python - "$yl_qwen_gpu" <<'PY'
import sys
from backend import manager, store
from backend.schemas import ModelConfig
assert not manager.active("model"), "先停正在运行的本项目推理"
config = store.get_config()
store.save_config(ModelConfig.model_validate({**config.model_dump(), "gpu_device": int(sys.argv[1])}))
PY
bash scripts/start-model.sh
bash scripts/status.sh
```

从 Windows 打开 PowerShell，使用目标服务器名称或 IP 做 SSH 转发，然后浏览 `http://127.0.0.1:8088/`。密码由管理员从目标机私有 `.env` 交付。

```powershell
$ylHostName = Read-Host '目标工作站主机名或 IP'
ssh -N -L 8088:127.0.0.1:8088 "ps@$ylHostName"
```

## 3. 方案 B · 新目录按锁文件重建

用于改变用户路径、重新编译后端，或生成运行包无法在目标平台加载的情况。先检查兼容性，选择确定能使用同版 CUDA 与合适 GPU 的工作站。此方式复用源码和权重摘要。

```bash
set -euo pipefail
read -r -p '要部署的 40 位 Git 提交: ' yl_release
[[ "$yl_release" =~ ^[0-9a-f]{40}$ ]]
test ! -e "$HOME/yuanling_qwen"
git clone https://github.com/duanyuqi987/yuanling_qwen.git "$HOME/yuanling_qwen"
cd "$HOME/yuanling_qwen"
git checkout --detach "$yl_release"
python3 -c 'import sys; assert sys.version_info[:2] == (3, 10), sys.version'
node --version
npm --version
bash scripts/install.sh
test -x /usr/local/cuda/bin/nvcc
bash scripts/install-backend.sh
bash scripts/install-generation.sh
```

`install-backend.sh` 的默认 CUDA 架构为 89。不同架构需要按目标卡审查并调整这项构建参数，再验证二进制与 GPU。`install-generation.sh` 的默认下载路线是 Python 3.10 的锁定 wheel。若目标已有经核实的同用户 CUDA 12.8 环境，可使用 `GENERATION_CUDA_SOURCE` 路线并核对所用 Python 的 ABI。仅有 Git 源码时，这一方案按所选环境生成新的二进制与依赖目录。

权重可从经过校验的运行包复制到新项目的 `models/`，然后按 2.4 重新校验。需要联网下载时，先看三个锁文件的体积和工作站余量，再运行固定版本下载。`download-model.sh` 和同镜像的生成权重下载支持保留断点。

```bash
cd "$HOME/yuanling_qwen"
bash scripts/download-model.sh
.venv/bin/python -m backend.generation_assets image
.venv/bin/python -m backend.generation_assets video
```

## 4. 迁移验收与回退

| 验收 | 实际检查 |
| --- | --- |
| 身份与版本 | 记录 Git 提交、`components.sha256`、CUDA/设备、监听地址。通过三组权重校验。 |
| 管理台 | `/health` 返回 `ok`，从实际入口登录，页面可见模型状态、日志和生成页。 |
| Qwen4 | 等模型状态 `ready` 为真。在「对话测试」做真实文本及图片请求。可运行 `bash scripts/smoke-test.sh` 查看接口级实测。 |
| 生成 | 在目的机运行 `.venv/bin/python -m backend.generation_check`。实际跑文生图、文生视频和图生视频，检查 `data/generation-acceptance.json`，并在管理台完整播放两个视频。 |
| 作品和配置 | 迁移模式下按任务编号打开一条原有成品，核对私有媒体、模型配置、画面尺寸、音轨和校验摘要。 |
| 开机行为 | 需要时在目标机「模型配置」重新启用用户级服务，检查 `bash scripts/autostart-status.sh`。 |

验收前保留源服务和传输包。目标机有问题时，从目标机停止本项目的用户服务或运行 `bash scripts/stop-server.sh`，客户端继续使用源机。完成正式切换后，先记录新增业务数据再处理新机回退。

2026-12-09 在 166 已核对实际库和路径，离线封装并解包过基础 Python 3.12.13 的 27 个依赖包。恢复后的 Python 与原可执行文件的 SHA-256 相同，并用现有生成环境的依赖成功导入 PyTorch、Z-Image 和 FlashAttention。SQLite 备份的完整性检查成功，从副本清除会话后生成记录仍可读取。完整大型运行包及第二台实体工作站仍需在实际迁移时完成验收。
