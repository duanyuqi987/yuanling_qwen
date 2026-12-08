# 最终验收报告

更新：2026-12-08 12:19:58（Asia/Shanghai）。真实模型已部署在166的ps用户下，未使用模拟模型或更换为其他代际。源码在Windows工程，运行和数据在 `/home/ps/yuanling_qwen`。

## 运行配置

控制台：http://192.168.35.166:8003；OpenAI API：http://192.168.35.166:8003/v1。实际模型ID：`unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M`，为官方Qwen4的社区量化，固定revision、文件大小及SHA256见 `model-manifest.json`。

三个文件共36083870240字节，全部SHA256通过。llama.cpp固定提交 `1579b02545274244eb159d204218d8dfab37baf0`，CUDA/SM89，4895个源文件与归档一致，二进制哈希见 `runtime-provenance.json`。

本实例使用GPU 2，32768上下文，单并发，最大输出2048。视觉和内置MTP已启用，草稿上限2；用户级开机启动保持关闭。底层推理仅监听127.0.0.1:8004。

## 对照需求的实际结果

| 检查 | 结果和实际证据 |
| --- | --- |
| 健康与models | 通过；底层实际就绪后才列出真实ID，停止/崩溃时models为空 |
| 非流式文本 | HTTP200，有真实模型输出 |
| SSE | 多个增量及[DONE]通过；MTP样例TTFT约0.260秒 |
| 中文 | 首都问题回答北京 |
| 英文 | 回答Two plus two equals four. |
| 长输入 | 8431个输入Token的重复材料，输出约定短语银杏桥；未做位置敏感检索或填满32768窗口测试 |
| JSON与工具 | JSON解析得到city=北京、country=中国；工具调用返回get_weather和city=北京，未代执行函数 |
| reasoning_effort | none/low/high/xhigh均成功并回答91；none无思考字段，其他有真实思考输出，未统计推理质量差异 |
| 图片 | 真正上传128×128合成红色PNG，回答红色 |
| 视频 | 真正编码的2秒合成MP4，经FFmpeg抽帧后回答红色；至多8帧，无音轨，不是原生连续视频 |
| 停止与重启 | 实际子进程退出，重启后真实2+2回答4 |
| 异常恢复 | 对确认身份的本项目llama子进程人为SIGKILL，正确报告失败，恢复后回答4；本次-9不是OOM证据 |
| 指标真实性 | 页面内存总量270029168640与系统一致；usage/timings来自后端；未知数据不填假值 |
| API Key | 无Key返回401，正确Key能查询和推理；前端不接收真实推理Key |
| 端口冲突 | 网关和模型实际监听冲突均拒绝；TIME_WAIT重绑回归通过 |
| 中断续传 | 中继实际中断后恢复已落盘分块，最后全部SHA256通过；普通HF路径未独立完成全部故障注入 |
| 内存保护 | 在真实模型启动链路注入1字节资源输入，启动被拒绝且未创建推理进程；未耗尽真实RAM/显存 |
| MTP | 真实创建草稿上下文，样例216草稿、124接受；MTP启用后完整多模态矩阵再次通过 |
| 用户级开机 | Linger和用户总线可用，真实enable/disable切换后恢复关闭，单元语法检查通过；未重启共享主机 |

接口/能力矩阵18项通过；真实模型生命周期与保护8项通过；Linux自动化安全及生命周期测试29项通过。Windows19项通过、10项因平台条件跳过，不替代Linux验证。

## 浏览器与性能

真实部署的Headless Chrome检查通过，1440/768/375布局无横向溢出、脚本错误0。登录、日志、预设、确认取消、复制地址及退出通过；运行中不显示重复加载的启动预算告警。另在浏览器实际发送SSE文本、PNG与MP4，最终输出4、红色、红色，见 `browser-inference-qa.json` 和 `screenshots/`。

三次基准均为32个输入Token、最多128个输出Token、单请求、MTP开启，存在前缀缓存复用；后端Decode分别128.43、122.93、143.71 tok/s。输出受128 Token上限限制，只是这三次请求的测量，不是任意文本、满上下文、并发或独占硬件的速度承诺。

一次测试后NVML观测，本项目llama进程显存25000MiB（约24.4GiB），不是峰值。RSS和全机空闲会变化，不把权重文件大小当驻留内存。原始数据见 `benchmark-results.json`、`mtp-response.json` 和 `final-runtime-snapshot.json`。

## 证据与边界

`acceptance-baseline.json`为MTP关闭时样例；`acceptance-results.json`为MTP和视觉开启后的18项；`model-operations.json`、`operations-check.json`保存实际生命周期；`model-manifest.json`、`model-verification.json`、`runtime-provenance.json`保存来源；`autostart-check.json`记录启动开关。`first-real-response.json`记录首次真实推理。

未验证：整机重启、65536及更大上下文、满32768输入、复杂视觉/OCR/运动时序、音频、生产并发和长期稳定性。没有提供训练数据及微调目标，本轮未执行训练。媒体结论仅覆盖列出的真实合成样本。后端提示定位任务可能需至少1024图像Token，本轮不承诺定位精度。

仍有一条Starlette/AnyIO弃用警告，未观察到相关功能失败。
