# 环境审计

审计日期：2026-12-08（Asia/Shanghai）。通过 SSH 以 `ps` 登录，部署不使用 root/sudo。采集来自命令输出，不根据截图推断。

| 项目 | 观测结果 |
| --- | --- |
| 部署主机 | 192.168.35.166，主机名 ps |
| 系统 | Ubuntu 22.04.5 LTS，Linux 6.8.0-138-generic，x86_64 |
| CPU | Intel Xeon Platinum 8481C，2 座，每座 56 核，224 逻辑线程 |
| 系统内存 | 270029168640 字节，约 251.5 GiB |
| 初次可用内存 | 约 33.9 GiB；开发期间约 27–34 GiB 波动，不能作为未来空闲保证 |
| Swap | 约 2 GiB，初次几乎已用满 |
| GPU | 4 张驱动报告为 NVIDIA GeForce RTX 4090 的设备，均报告 49140 MiB 总显存，SM89；按实际驱动读数记录，不据此判断板卡改装情况 |
| 驱动 / CUDA | NVIDIA 595.80 / CUDA 13.2，存在 /usr/local/cuda/bin/nvcc |
| GPU 初始空闲 | 每卡约 12–33 GiB，均存在其他计算或图形进程；未停止这些任务 |
| 根分区 | 约 3.7 TiB，初次可用约 224 GiB，使用率 94%；模型目录与根分区同盘 |
| Python / 系统 pip | Python 3.10.12 / pip 22.0.2 |
| Node / npm | v24.22.3 / 12.2.3 |
| Git / Docker / CMake | 2.34.1 / 29.10.1 / 4.5.0 |
| uv | 初次 PATH 未找到 |
| Xcode / Apple Silicon | Linux 平台，不适用 |
| 已有当前用户模型缓存 | /home/ps/.cache/huggingface 初次未发现；未搜索或复用其他用户的模型 |
| MLX / oMLX / mlx-lm / mlx-vlm | 此平台不采用；未为本项目安装 |
| vLLM / SGLang / Transformers | 初次系统 Python 未检测到相关包；不修改其他人的 Conda 环境 |
| llama.cpp / Ollama | 初次 PATH 未找到；为本项目单独构建固定 llama.cpp |
| 仓库 | Windows 初始只有 提示词.md，没有 Git 历史或模型管理项目 |

检查过 `8000、8001、8002、8003、8004、3000、5173`。初次仅 8000 有监听；不改变已有服务。实际管理台部署到 192.168.35.166:8003，推理后端预留本机 8004。

源码：`D:\ProgramWork\yuanling_qwen`。运行及数据：`/home/ps/yuanling_qwen`。密钥在权限 600 的 `.env`；数据和运行记录目录权限为 700。SSH 密码没有写入工程文件。

网络：初次 166 直连 Hugging Face 报 Network is unreachable；镜像大文件有超时。用户开启 VPN 后，官方元数据接口返回 200，但权重 CDN 吞吐仍较低，因此提供本机固定文件中继。无论通道如何，最终校验相同 SHA256。未修改 DNS、系统代理或 pip 全局配置。

主要审计命令：`uname -a`、`cat /etc/os-release`、`lscpu`、`free -b`、`df -h`、`nvidia-smi --query-gpu=...`、`ss -ltnp`、`command -v ...`、Python importlib.metadata。实时状态应以管理台新采样为准。
