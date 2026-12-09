# 元灵 · Qwen4 本地模型管理

Windows 保存工程源码；Linux 主机 `192.168.35.166` 的 `/home/ps/yuanling_qwen` 部署服务，使用普通用户 `ps`。模型、断点、数据库、日志与构建产物存储在该用户的项目目录。**功能实现不等于模型验收通过**；请查看 [验收报告](docs/acceptance-report.md) 的当前实测状态。

## 架构与模型身份

React + TypeScript + Vite 控制台由 FastAPI 在同一个端口提供；SQLite 保存登记、会话、请求测量与能力证据。网关统一提供 OpenAI 兼容接口，受控 llama.cpp 子进程仅监听本机。管理台使用 HttpOnly 登录会话，推理接口使用独立 API Key。前端不接收真实推理 Key。

原始模型为 `Qwen/Qwen4-35B-A3B`。实际部署文件是 `unsloth/Qwen4-35B-A3B-GGUF` 的 `UD-Q4_K_M` 两个分片和 F16 视觉投影，Apache-2.0；真实服务 ID 为 `unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M`，不会冒充官方 BF16 文件。文件 revision、大小和 SHA256 在 [固定清单](docs/model-manifest.json)。llama.cpp 固定官方提交 `1579b02545274244eb159d204218d8dfab37baf0`（v1.1.1）。

本机为 NVIDIA Linux，Apple MLX 不适用。当前 vLLM 官方高效配方面向较新的计算卡，SM89 需要额外算子验证，且此机已有其他计算任务。第一条部署路径采用 GGUF、显式 CPU PLE 与 GPU 主体权重，见 [后端评估](docs/backend-evaluation.md)。

本次运行实例：GPU 2、32768上下文、单并发，视觉和MTP已启用；用户级开机启动保持关闭。真实文本、SSE、图片、视频抽帧和故障恢复已通过样例验收。

## 安装、下载与运行

在 166 的工程目录运行，不需要 sudo：

```bash
cd /home/ps/yuanling_qwen
bash scripts/install.sh
bash scripts/install-backend.sh
bash scripts/download-model.sh
tail -f logs/download.log
bash scripts/verify-model.sh
bash scripts/start-server.sh
bash scripts/start-model.sh
bash scripts/status.sh
```

首次安装会生成 `.env`，权限为 600。已存在的 `.env` 不会被覆盖。安装依赖使用独立 `.venv`；Linux 完整版本锁定在 `backend/requirements.lock`，前端使用 `frontend/package-lock.json`。构建默认只使用四个 CPU 任务，可用 `BUILD_JOBS` 调整。不会更新驱动、安装系统级服务或终止其他用户的进程。

```bash
# 下载任务和校验任务均异步运行，以日志和管理台状态为准。
HF_ENDPOINT=https://huggingface.co bash scripts/download-model.sh
# 可选镜像：设置 HF_ENDPOINT；所有文件仍按锁定的官方清单哈希验证。
HF_ENDPOINT=https://hf-mirror.com bash scripts/download-model.sh

bash scripts/stop-model.sh
bash scripts/stop-server.sh       # 同时停止本项目推理进程
bash scripts/restart-server.sh
```

管理台默认地址为 `http://127.0.0.1:8003`；此部署实例在 `.env` 中明确设置 `MANAGER_HOST=192.168.35.166`，因此可从局域网访问 **http://192.168.35.166:8088**。网关与管理台共用端口，后端默认为 `127.0.0.1:8004`。端口冲突会拒绝启动，不自动换端口。

初次登录从服务器 `.env` 读取 `ADMIN_PASSWORD`。Windows 私有访问文件 `.env.remote-access` 保存本次部署凭据，已加入 Git 忽略；不要分享它。网页不会返回 API Key。修改密钥或监听地址后重启网关。跨不可信网络使用 SSH 隧道或可信 HTTPS 反向代理。

```powershell
ssh -N -L 18088:192.168.35.166:8088 ps@192.168.35.166
```

随后访问 `http://127.0.0.1:18088`。若把服务器 `.env` 恢复为默认本机监听，则隧道目标相应改为 `127.0.0.1:8003`。

## 下载通道故障与本机中继

正常路径使用官方 `huggingface_hub`，支持断点和固定 revision。若 166 不能稳定访问权重 CDN，而 Windows 已有可用网络，可以使用附带的中继工具：它只读取固定清单里的三个文件，直接写入 166，不把大权重留在 Windows；分块断点存储在模型目录，最后由服务器做完整 SHA256 校验。

```powershell
npm ci --prefix tools
$relayCredential = Get-Credential -UserName ps -Message '输入166的SSH密码，仅本次进程使用'
$env:QWEN_SSH_PASSWORD = $relayCredential.GetNetworkCredential().Password
node tools/relay-model.mjs
Remove-Item Env:QWEN_SSH_PASSWORD
```

中继固定校验本次已记录的 SSH 主机公钥指纹；服务器更换公钥时应人工核验并更新工具，不能关闭核验。关闭中继后，看守会超时退出，断点文件保留。重新运行同一个工具可恢复。模型管理 API 不提供任意下载 URL 或 Shell。

## OpenAI 兼容 API

实际地址为 `http://192.168.35.166:8088/v1`。`/health` 只表示网关存活；模型未就绪时 `/v1/models` 返回空数组，对话返回 503。

```bash
# 在服务器执行：用 dotenv 读取 .env；避免把真实 Key 写入命令历史。
.venv/bin/python - <<'PY'
from backend.settings import settings
import httpx
headers = {"Authorization": f"Bearer {settings.api_key}"}
base = f"http://{settings.host}:{settings.port}"
print(httpx.get(base + "/v1/models", headers=headers, trust_env=False).json())
PY
```

通用 curl 示例（先在当前终端设置自己的 `QWEN_API_KEY`）：

```bash
curl http://192.168.35.166:8088/v1/chat/completions \
  -H "Authorization: Bearer $QWEN_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"model":"unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M","messages":[{"role":"user","content":"你好，请介绍你自己。"}],"max_tokens":256,"reasoning_effort":"none"}'
```

将 `"stream":true` 加入请求可使用 SSE。工具调用只返回函数调用信息，本项目不代替客户端执行函数或 Shell。结构化输出使用 OpenAI 风格 `response_format`。

Python SDK 示例（客户端另行安装 `openai`）：

```python
import os
from openai import OpenAI

client = OpenAI(base_url="http://192.168.35.166:8088/v1", api_key=os.environ["QWEN_API_KEY"])
response = client.chat.completions.create(
    model="unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M",
    messages=[{"role": "user", "content": "用中文解释混合专家模型。"}],
    reasoning_effort="none",
    max_tokens=256,
)
print(response.choices[0].message.content)
```

## 图片与视频

图片必须在配置中启用视觉、重新加载并通过独立测试后，才算该部署支持。为避免服务端访问任意地址，网关只接受 PNG/JPEG/WebP 的 base64，不接受任意网络 URL 或服务器文件路径。

```python
import base64
from pathlib import Path

image = "data:image/png;base64," + base64.b64encode(Path("test.png").read_bytes()).decode()
response = client.chat.completions.create(
    model="unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M",
    messages=[{"role": "user", "content": [
        {"type": "text", "text": "描述图中内容。"},
        {"type": "image_url", "image_url": {"url": image}},
    ]}],
    max_tokens=256,
    reasoning_effort="none",
)
print(response.choices[0].message.content)
```

视频采用**明确标注的抽帧理解**：只接受内联MP4，最长30秒、10MiB、1920×1080，FFmpeg只解码经过探测的第一视频轨，最多抽取8帧，不含音轨。它不能保证捕捉帧间事件，不能称为原生连续视频理解。仍需在本部署完成模型语义验收后，才标为实测通过：

```json
{"model":"unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M","messages":[{"role":"user","content":[{"type":"input_video","input_video":{"data":"BASE64_VIDEO"}},{"type":"text","text":"描述视频"}]}]}
```

## 本地图片和视频生成

登录 [生成工作台](http://192.168.35.166:8088/#generation) 后可选择文生图、文生视频或图生视频。图生视频支持 PNG、JPEG、WebP 参考图，也可以直接使用站内生成的图片。图片输出 PNG，视频输出 24 帧/秒的 H.264 MP4，无音轨。作品可以预览和下载。

横屏 720p 预设由 Wan 生成 1280 × 704 画面，编码时上下各补 8 像素，输出 1280 × 720。选择 121 帧可得到约 5.04 秒的视频。

小说改编、定妆和 8 镜试片见[小说到视频的一体化制作流程](docs/novel-to-video-production.md)。更换计算主机时使用[工作站部署与迁移手册](docs/workstation-deployment.md)。

生成由两套独立权重完成。Z-Image-Turbo 负责文生图，Wan2.2 TI2V 5B 负责文生视频和图生视频。[生成权重清单](docs/generation-manifest.json) 固定仓库版本及所有必需文件的完整摘要。管理台在权重校验与对应环境就绪后开放提交。Windows 不需要保存生成权重。

在 166 上用 `ps` 执行：

```bash
cd /home/ps/yuanling_qwen
bash scripts/install-generation.sh
.venv/bin/python -m backend.generation_assets image
.venv/bin/python -m backend.generation_assets video
.venv/bin/python -m backend.generation_check
```

下载命令保留断点，可原样重跑。已有项目内 `runtime/download-tools/usr/bin/aria2c` 时，可给下载命令加 `--mirror`，通过已核对摘要的 ModelScope 文件并行续传。镜像传输结束仍按固定清单进行完整校验；原始权重和校验记录位于 `models/generation/`。首次安装可选用 `GENERATION_CUDA_SOURCE` 指定同一用户已有的 PyTorch 2.8 CUDA 12.8 环境，脚本核验版本并把所需软件包复制到独立环境。可选的 `GENERATION_WHEELHOUSE` 指定已备齐依赖的离线轮子目录。

工作时段可使用 `.venv/bin/python -m backend.generation_assets --mirror --limit-mib 3 image`，把图片权重传输限制在约 3 MiB/s。如果完整摘要不匹配，保留日志，将对应的坏文件移到项目内的备份位置后再续传，管理命令不会替你删除文件。

每次只运行一个生成任务。任务由 SQLite 保存，等待资源时页面会提供原因。调度保留系统内存与显存余量，避开已配置的 Qwen4 显卡，错开两类模型的冷加载。生成进程有 45 分钟上限。用户级 systemd 单元整体停止时，其进程组随单元退出。生成作品和参考图保存在 `data/generation/<任务ID>/`，通过现有登录会话访问。下载、生成及安装日志可在“运行日志”页查看。

验收命令会在正式队列中提交三份小样并使用显卡，结果保存在 `data/generation-acceptance.json`。建议从 512×512 或 1024×1024 图片、640×384 两秒视频开始使用。高清和更长视频的实际耗时取决于当时的资源。

## 资源、上下文与指标

锁定文件约 36.1 GB（33.6 GiB），建议为模型、构建、断点及日志准备至少 50 GiB 空闲磁盘。不要从“激活 3B”推断只有 3B 权重；模型另有 PLE 和 MTP 参数。

默认上下文 32768、单并发、最大输出 2048。可配置 65536 / 131072 / 262144 或其他值，但大上下文第一次启动必须在界面二次确认执行试验。健康检查通过只证明加载成功，不证明整个窗口已经填满测试。每次启动都会重新检查真实可用内存和指定 GPU 的空闲显存。

权重、KV 和运行缓冲的预算在 [内存与上下文说明](docs/context-and-memory.md)。资源不足会阻止启动。请求统计只来自真实后端 usage；吞吐来自后端 timings，缺失显示短横线。Wired 在此 Linux 上显示“不支持”；页面不生成演示性能数据。

## 验证与排障

配置页提供默认关闭的“开机自动启动”：只管理 `ps` 自己的 `~/.config/systemd/user/yuanling-qwen.service`。仅在用户总线和 Linger 已可用时允许启用，不使用 sudo；166 当前满足条件。启用后不改动当前进程，未来开机先启动管理台，再检查已校验权重和资源后尝试加载，最多等待两分钟，不自动下载或抢占资源。已有不同的自定义同名单元会拒绝覆盖。单元模板在 `deploy/yuanling-qwen.service`，通过真实 systemd 语法校验；本轮未重启整机验证开机行为。

```bash
bash scripts/autostart-status.sh
systemctl --user is-enabled yuanling-qwen.service
```

```bash
.venv/bin/python -m pytest backend/tests -q
bash scripts/smoke-test.sh
bash scripts/benchmark.sh
# 以下会中断模型，仅在确认无真实对话请求时执行：
bash scripts/verify-lifecycle.sh --confirm
tail -n 100 logs/model.log
tail -n 100 logs/manager.log
tail -n 100 logs/download.log
```

冒烟/基准结果写入 `data/acceptance-results.json`、`data/benchmark-results.json`。真实模型未加载时推理项标为 blocked，返回退出码 2。边界测试中明确标注的模拟传输只用于验证取消清理，不充当模型能力证据。

- 下载超时：检查 `HF_ENDPOINT` 与服务器本身的网络；可以重试或使用本机中继。不要删除 `.incomplete` 或 `.relay.json` 断点。
- 校验失败：保留日志与文件调查，不用空文件或 LFS 指针替换。
- 资源不足：在控制台查看当前内存预算；安排独立资源，不要终止其他人的训练。
- 端口占用：调整停止状态模型端口，或修改 `.env` 网关端口后重启；不自动抢占。
- 进程异常：日志显示真实退出码；-9/137 可能为 OOM，需结合系统日志判断。停止会核对 PID、创建时间、命令和用户身份，不按进程名误杀。
- 登录失败时，确认 `ADMIN_PASSWORD` 满足默认的 12 位长度要求，推理 API Key 至少 24 位。可以通过本实例的 `ADMIN_PASSWORD_MIN_LENGTH` 配置管理密码长度下限，最低可设为 10。更新后重新启动网关。

## 卸载与数据边界

先运行 `bash scripts/stop-server.sh`，若有下载任务在管理 API 取消，或结束正在使用的本机中继；确认无本项目活动进程。所有安装和数据只位于 `/home/ps/yuanling_qwen`，不安装系统服务，不改动共享 CUDA。

若曾启用开机选项，先在配置页关闭；也可执行 `systemctl --user disable yuanling-qwen.service`。再根据自己的保留决定手动移走或删除**已核对的完整项目目录**，以及本项目创建的用户单元文件，然后 `systemctl --user daemon-reload`。不删除其他用户单元、不修改Linger。删除模型登记会关闭该模型的开机选项，不删除权重。

训练数据与微调目标尚未提供，本轮没有执行训练。
