# 模型与后端核验

日期：2026-12-08。以下是上游事实与本机验证的分层记录。

## 模型身份和结构

[官方模型卡](https://huggingface.co/Qwen/Qwen4-35B-A3B)、[官方仓库](https://github.com/QwenLM/Qwen4) 已核验存在。官方配置保存在 `official-config.json`，来自固定 revision `e45bb9529f2e6c3f4c2c91984926a3e1619f296d`。

`model_type=qwen4_moe`，`Qwen4MoeForConditionalGeneration`，40 个文本层，3:1 线性注意力/全注意力混合；Gated DeltaNet、QSA、PLE、四路残差及内置 MTP 结构均需后端支持。主模型标称 35B/激活约3B，另有约20B PLE和2B MTP，不能仅按35B或3B估算所有权重。配置中的原生最大上下文为 1048576，带视觉编码器和图像/视频 token；官方配置包含视频预处理字段，并不等于本机 API 已经支持视频。

## 可用方案

| 后端 | 上游证据 | 本机判断 |
| --- | --- | --- |
| vLLM | [官方配方](https://recipes.vllm.ai/Qwen/Qwen4-35B-A3B)，Qwen4 专用镜像、QSA/MTP/视觉路径 | 官方配方偏较新计算卡；4090 SM89 算子未在此验证。FP8主体和PLE仍有显著资源需求，不直接照搬 Blackwell 参数 |
| SGLang | [官方教程](https://docs.sglang.io/cookbook/autoregressive/Qwen/Qwen4-35B-A3B)，有专用镜像/支持分支、不同设备配方 | 未在本机安装或实测；不能凭包名判定稳定支持 |
| Transformers | 官方模型页给出多模态加载方式；配置记录 5.26.0.dev0 | BF16全文件约113.7GB，当前共享资源不适合先走全量路径 |
| llama.cpp | [v1.1.1发布记录](https://github.com/ggml-org/llama.cpp/releases/tag/v1.1.1)明确列Qwen4支持；[固定提交服务器说明](https://github.com/ggml-org/llama.cpp/blob/1579b02545274244eb159d204218d8dfab37baf0/tools/server/README.md) | 选作首条本机路径；以CUDA编译、真实加载和逐项验收判断实际支持 |
| Apple MLX 系列 | [Qwen官方仓库](https://github.com/QwenLM/Qwen4)和[HF合作发布说明](https://huggingface.co/blog/qwen4)区分MLX文本和视觉生态 | 当前Linux不适用，未安装；未声称oMLX、mlx-lm和mlx-vlm能力相同 |

## 固定量化文件

[Unsloth GGUF仓库](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) 的模型元数据指向官方 Qwen4，许可证 Apache-2.0。revision `252c8a4e6592fd0e6e9a603f0230eb55eddcbe5c`，锁定 `UD-Q4_K_M` 两个分片和 `mmproj-F16.gguf`，共36083870240字节。完整文件清单与SHA256见 `model-manifest.json`。

这是社区量化，不是官方BF16。界面和API使用真实量化模型ID。下载后验证魔数、文件大小和SHA256，不接受LFS指针。大小相符不能代替哈希校验。

[量化作者说明](https://unsloth.ai/docs/models/qwen4)记录最后一个分片为PLE表，并给出 `--load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU`。本项目显式采用这个放置方法，不更换PLE精度，不下载其他精度表。

llama.cpp 的 `LLAMA_API_KEY` 环境变量和 `--no-webui`、`--jinja`、`--metrics`、`--override-tensor` 等参数已检查固定提交源码。后端密钥不出现在启动命令行。

## 能力边界

- 文本、流式、工具、结构化与 reasoning_effort：实现了透传和输入验证，是否成功取决于实际模型验收；UI不因实现接口就标为通过。
- 图片：只有显式加载视觉投影后才接受base64图片，仍需语义测试；禁止任意URL或本机文件路径。
- 视频：网关接受受限内联MP4，FFmpeg最多抽8帧；不含音轨，不是原生连续视频输入。像素、时长、轨道与线程边界已测试，语义能力仍待真实模型验证。
- MTP：实际编译的固定后端提供draft-mtp参数；界面可配置实验启动，默认关闭。未实测时不标为通过，不宣称加速收益。
- 开机自动启动：实现可选用户级systemd单元，默认关闭；166的Linger与用户总线已核验可用，模板通过真实systemd语法校验，未实施主机重启验收。不安装系统级服务。

本机事实与测试输出以 `acceptance-report.md` 为准；上游宣传的吞吐和测试分数不作为本机指标。
