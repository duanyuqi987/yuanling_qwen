import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import {
  Activity,
  ArrowDownToLine,
  ArrowUpRight,
  Check,
  ChevronRight,
  CircleHelp,
  Clipboard,
  Cpu,
  Database,
  FileCheck2,
  HardDrive,
  ImagePlus,
  Film,
  Layers3,
  LoaderCircle,
  LogOut,
  MessageSquare,
  Play,
  Power,
  RefreshCw,
  RotateCw,
  Send,
  Settings2,
  ShieldCheck,
  Sparkles,
  Square,
  Terminal,
  Trash2,
  X,
} from "lucide-react";
import { api, size, copyAddress } from "./api";
import Generation from "./Generation";

type Tab = "models" | "config" | "logs" | "chat" | "generation";
type Confirm = { action: string; title: string; text: string } | null;
const names: Record<string, string> = {
  not_installed: "未安装",
  downloaded: "已下载",
  starting: "启动中",
  stopping: "停止中",
  running: "运行中",
  failed: "启动失败",
};

/** 显示真实指标，缺失值显示短横线。 */
function Metric({
  label,
  value,
  hint,
}: {
  label: string;
  value: any;
  hint?: string;
}) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value ?? "—"}</strong>
      {hint && <small>{hint}</small>}
    </div>
  );
}

/** 用已采集的内存样本绘制曲线，不填充模拟历史。 */
function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return <span className="muted">正在采集真实样本</span>;
  const points = values
    .map((v, i) => `${(i / (values.length - 1)) * 200},${40 - v * 36}`)
    .join(" ");
  return (
    <svg
      className="spark"
      viewBox="0 0 200 44"
      role="img"
      aria-label="本次会话内存使用率曲线"
    >
      <polyline
        points={points}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
      />
    </svg>
  );
}

/** 管理台：认证、轮询、操作反馈和各功能页。 */
export default function App() {
  const [authenticated, setAuthenticated] = useState<boolean | null>(null);
  const [password, setPassword] = useState("");
  const [tab, setTab] = useState<Tab>(() => location.hash === "#generation" ? "generation" : "models");
  const [overview, setOverview] = useState<any>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [frequency, setFrequency] = useState(5);
  const [last, setLast] = useState<Date | null>(null);
  const [history, setHistory] = useState<number[]>([]);
  const [confirm, setConfirm] = useState<Confirm>(null);

  useEffect(() => {
    const expired = () => { setAuthenticated(false); setOverview(null); };
    window.addEventListener("yuanling:auth-expired", expired);
    return () => window.removeEventListener("yuanling:auth-expired", expired);
  }, []);

  /** 拉取主机和模型状态；失败保留上次数据并明确提示。 */
  const refresh = useCallback(async () => {
    try {
      const data = await api("/api/overview");
      setOverview(data);
      setLast(new Date());
      setError("");
      setHistory((old) => [
        ...old.slice(-35),
        data.system.memory.used / data.system.memory.total,
      ]);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    api("/api/session")
      .then(() => setAuthenticated(true))
      .catch(() => setAuthenticated(false));
  }, []);
  useEffect(() => {
    if (!authenticated) return;
    void refresh();
    const timer = window.setInterval(refresh, frequency * 1000);
    return () => window.clearInterval(timer);
  }, [authenticated, frequency, refresh]);

  /** 验证管理密码；密码仅发送到同源服务并立即清空表单。 */
  async function login(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("/api/login", "POST", { password });
      setPassword("");
      setAuthenticated(true);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  /** 只调用服务端操作白名单；错误向用户保留具体原因。 */
  async function operate(action: string) {
    setConfirm(null);
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const start = action === "start" || action === "start-trial";
      await api(
        `/api/model/${start ? "start" : action}`,
        "POST",
        start ? { context_trial: action === "start-trial" } : { confirm: true },
      );
      setNotice(
        action === "download"
          ? "下载任务已提交，可在日志页查看进度。"
          : action === "verify"
            ? "完整哈希校验已开始。"
            : "操作已提交，正在刷新实际状态。",
      );
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (authenticated === null)
    return (
      <div className="loading">
        <LoaderCircle className="spin" />
        正在连接管理服务
      </div>
    );
  if (!authenticated)
    return (
      <div className="login-page">
        <div className="login-art">
          <div className="brand">
            <Layers3 size={25} />
            YUANLING<span>LOCAL INTELLIGENCE</span>
          </div>
          <div>
            <span className="eyebrow">YOUR MODELS. YOUR MACHINE.</span>
            <h1>
              让智能，
              <br />
              在本地运行。
            </h1>
            <p>
              从模型文件到每一次推理，
              <br />
              掌握自己的计算与数据。
            </p>
            <div className="login-line" />
          </div>
          <small>QWEN4 / LOCAL MODEL CONSOLE</small>
        </div>
        <form className="login-panel" onSubmit={login}>
          <ShieldCheck size={30} className="accent" />
          <span className="eyebrow">安全访问</span>
          <h2>登录模型控制台</h2>
          <p>输入服务器配置的管理密码。</p>
          <label htmlFor="password">管理密码</label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            maxLength={256}
            autoFocus
          />
          <button className="primary" disabled={busy}>
            {busy ? (
              <LoaderCircle className="spin" size={16} />
            ) : (
              <ArrowUpRight size={16} />
            )}
            进入控制台
          </button>
          {error && (
            <div role="alert" className="error">
              {error}
            </div>
          )}
          <small>
            密码保存在服务器的 .env 中。
            <br />
            推理 API Key 不会传入页面。
          </small>
        </form>
      </div>
    );

  const model = overview?.model;
  const config = model?.config;
  const running = model?.state === "running";
  const pending = model?.download.state === "running";
  const totalBytes =
    overview?.files.reduce((sum: number, f: any) => sum + f.size, 0) ?? 0;
  const actualBytes =
    overview?.files.reduce(
      (sum: number, f: any) => sum + Math.min(f.actual_size, f.size),
      0,
    ) ?? 0;
  const downloadBytes = Math.max(
    actualBytes,
    model?.download?.progress?.bytes ?? 0,
  );
  const nav = [
    { id: "models", name: "模型概览", icon: Layers3 },
    { id: "chat", name: "对话测试", icon: MessageSquare },
    { id: "generation", name: "生成", icon: Sparkles },
    { id: "logs", name: "运行日志", icon: Terminal },
    { id: "config", name: "模型配置", icon: Settings2 },
  ] as const;
  return (
    <div className="app-shell">
      <aside>
        <div className="brand">
          <Layers3 size={23} />
          元灵<span>LOCAL CONSOLE</span>
        </div>
        <div className="workspace-label">工作空间</div>
        <nav>
          {nav.map((item) => (
            <button
              key={item.id}
              className={tab === item.id ? "selected" : ""}
              onClick={() => {
                setTab(item.id);
                if (item.id === "generation" || location.hash === "#generation") {
                  window.history.replaceState(null, "", item.id === "generation" ? "#generation" : location.pathname + location.search);
                }
              }}
            >
              <item.icon size={17} />
              {item.name}
              {tab === item.id && <ChevronRight size={14} />}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="host">
            <span className="status-dot" />
            <div>
              <strong>{overview?.system.hostname ?? "连接中"}</strong>
              <small>{overview ? "NVIDIA · Linux 主机" : "正在读取环境"}</small>
            </div>
          </div>
          <button
            onClick={async () => {
              await api("/api/logout", "POST");
              setAuthenticated(false);
              setOverview(null);
            }}
          >
            <LogOut size={15} />
            退出登录
          </button>
        </div>
      </aside>
      <main>
        <header>
          <div className="breadcrumb">
            工作空间 <ChevronRight size={13} />
            <span>{nav.find((x) => x.id === tab)?.name}</span>
          </div>
          <div className="header-right">
            <span className="local-badge">
              <ShieldCheck size={13} />
              本地部署
            </span>
            <span className="avatar">PS</span>
          </div>
        </header>
        <div className="page">
          <div className="page-heading">
            <div>
              <div className="eyebrow">MODEL OPERATIONS</div>
              <h1>
                {tab === "models"
                  ? "本地模型管理"
                  : tab === "chat"
                    ? "对话测试"
                    : tab === "generation"
                      ? "图片与视频生成"
                      : tab === "logs"
                        ? "运行日志"
                        : "模型配置"}
              </h1>
              <p>
                {tab === "models"
                  ? "每一个模型，每一份资源，都有据可查。"
                  : tab === "chat"
                    ? "直接连接当前推理服务，查看真实输出。"
                    : tab === "generation"
                      ? "在 166 本地生成、预览和下载作品。"
                      : tab === "logs"
                        ? "查看下载、校验与推理进程的原始记录。"
                        : "控制模型的加载方式与推理参数。"}
              </p>
            </div>
            <div className="refresh-controls">
              <select
                aria-label="刷新频率"
                value={frequency}
                onChange={(e) => setFrequency(Number(e.target.value))}
              >
                <option value={5}>每 5 秒刷新</option>
                <option value={10}>每 10 秒刷新</option>
                <option value={30}>每 30 秒刷新</option>
              </select>
              <button
                className="icon-button"
                aria-label="立即刷新"
                onClick={() => void refresh()}
              >
                <RefreshCw size={17} />
              </button>
            </div>
          </div>
          {overview?.network.lan && (
            <div className="network-note">
              <ShieldCheck size={15} />
              <span>
                当前监听局域网地址 · 已启用登录与 API 鉴权。HTTP
                链路未加密，跨不可信网络请使用 SSH 隧道。
              </span>
            </div>
          )}
          {error && (
            <div role="alert" className="error dismiss">
              {error}
              <button aria-label="关闭错误提示" onClick={() => setError("")}>
                <X size={16} />
              </button>
            </div>
          )}
          {notice && (
            <div role="status" className="notice dismiss">
              {notice}
              <button aria-label="关闭操作提示" onClick={() => setNotice("")}>
                <X size={16} />
              </button>
            </div>
          )}
          {!overview ? (
            <div className="empty">
              <LoaderCircle className="spin" />
              正在读取服务器指标
            </div>
          ) : (
            <>
              {tab === "models" && (
                <>
                  <section className="system-grid">
                    <div className="system-card">
                      <div className="card-label">
                        <Layers3 size={15} />
                        已登记模型<span>REGISTRY</span>
                      </div>
                      <div className="big-number">
                        {overview.model_count}
                        <small>个</small>
                      </div>
                      <div className="system-bottom">
                        <span>{running ? "1 个正在运行" : "等待模型就绪"}</span>
                        <span className={running ? "accent" : "muted"}>●</span>
                      </div>
                    </div>
                    <div className="system-card memory-card">
                      <div className="card-label">
                        <Cpu size={15} />
                        系统内存<span>MEMORY</span>
                      </div>
                      <div className="big-number">
                        {size(overview.system.memory.used)}
                        <small>/ {size(overview.system.memory.total)}</small>
                      </div>
                      <div className="memory-bottom">
                        <div>
                          <span>
                            可用 {size(overview.system.memory.available)}
                          </span>
                          <div className="bar">
                            <i
                              style={{
                                width: `${(overview.system.memory.used / overview.system.memory.total) * 100}%`,
                              }}
                            />
                          </div>
                        </div>
                        <Sparkline values={history} />
                      </div>
                    </div>
                    <div className="system-card">
                      <div className="card-label">
                        <HardDrive size={15} />
                        模型磁盘<span>STORAGE</span>
                      </div>
                      <div className="big-number">
                        {size(overview.system.disk.free)}
                        <small>可用</small>
                      </div>
                      <div className="system-bottom">
                        <span>总容量 {size(overview.system.disk.total)}</span>
                        <span>
                          {(
                            (overview.system.disk.free /
                              overview.system.disk.total) *
                            100
                          ).toFixed(1)}
                          % 剩余
                        </span>
                      </div>
                    </div>
                  </section>
                  <section className="gpu-strip">
                    {overview.system.gpus.map((gpu: any) => (
                      <div key={gpu.index}>
                        <Cpu size={17} />
                        <div>
                          <strong>
                            GPU {gpu.index}{" "}
                            <span>
                              {gpu.name.replace("NVIDIA GeForce ", "")}
                            </span>
                          </strong>
                          <small>
                            空闲 {size(gpu.free)} / {size(gpu.total)}
                          </small>
                        </div>
                        <span className="gpu-usage">{gpu.utilization}%</span>
                      </div>
                    ))}
                  </section>
                  <div className="section-heading">
                    <h2>
                      模型工作区 <span>{overview.model_count}</span>
                    </h2>
                    <span className="muted">真实状态 · 独立进程</span>
                  </div>
                  {config ? (
                    <section className="model-card">
                      <div className="model-top">
                        <div className="model-symbol">
                          Q<span>4</span>
                        </div>
                        <div className="model-title">
                          <div>
                            <h2>{config.name}</h2>
                            <span className={`state state-${model.state}`}>
                              <span />
                              {names[model.state] ?? model.state}
                            </span>
                          </div>
                          <code>{config.model_id}</code>
                          <div className="tags">
                            <span>MoE · 35B / 3B</span>
                            <span>{config.quantization}</span>
                            <span>{config.backend}</span>
                            <span>:{config.port}</span>
                          </div>
                        </div>
                        <button
                          className="icon-button"
                          aria-label="打开模型配置"
                          onClick={() => setTab("config")}
                        >
                          <Settings2 size={19} />
                        </button>
                      </div>
                      <div className="model-meta">
                        <span>
                          <Database size={13} />
                          权重来源：Unsloth · 官方 Qwen4 量化
                        </span>
                        <span>Apache-2.0</span>
                        <span className="revision">
                          {overview.provenance.revision.slice(0, 12)}
                        </span>
                      </div>
                      <div className="model-stats">
                        <Metric
                          label="权重文件"
                          value={size(actualBytes)}
                          hint={`清单总量 ${size(totalBytes)}`}
                        />
                        <Metric
                          label="进程内存"
                          value={size(model.process_memory)}
                          hint="本项目推理进程 RSS 合计"
                        />
                        <Metric
                          label="当前上下文"
                          value={config.context_length.toLocaleString()}
                          hint="原生最大 1,048,576"
                        />
                        <Metric
                          label="运行时长"
                          value={
                            model.uptime == null
                              ? "—"
                              : `${Math.floor(model.uptime / 60)} 分 ${Math.floor(model.uptime % 60)} 秒`
                          }
                          hint={
                            model.verified
                              ? "SHA256 已校验"
                              : "等待完整哈希校验"
                          }
                        />
                      </div>
                      <div className="performance">
                        <Metric
                          label="当前请求"
                          value={overview.metrics.active_requests}
                        />
                        <Metric
                          label="排队请求"
                          value={overview.metrics.queue}
                        />
                        <Metric
                          label="平均首 Token"
                          value={
                            overview.metrics.ttft == null
                              ? "—"
                              : `${overview.metrics.ttft.toFixed(2)} s`
                          }
                        />
                        <Metric
                          label="Prefill 吞吐"
                          value={
                            overview.metrics.prefill == null
                              ? "—"
                              : `${overview.metrics.prefill.toFixed(1)} tok/s`
                          }
                        />
                        <Metric
                          label="Decode 吞吐"
                          value={
                            overview.metrics.decode == null
                              ? "—"
                              : `${overview.metrics.decode.toFixed(1)} tok/s`
                          }
                        />
                        <Metric
                          label="缓存命中率"
                          hint={`专属磁盘缓存 ${size(model.cache_bytes)}`}
                          value={
                            overview.metrics.cache_hit == null
                              ? "—"
                              : `${overview.metrics.cache_hit.toFixed(1)}%`
                          }
                        />
                      </div>
                      {(pending ||
                        (actualBytes > 0 && actualBytes < totalBytes)) && (
                        <div className="download-progress">
                          <div>
                            <span>
                              {pending
                                ? "下载 / 校验任务正在运行"
                                : "权重文件尚未完整"}
                            </span>
                            <span>
                              {((downloadBytes / totalBytes) * 100).toFixed(1)}%
                              已落盘
                            </span>
                          </div>
                          <div className="bar">
                            <i
                              style={{
                                width: `${(downloadBytes / totalBytes) * 100}%`,
                              }}
                            />
                          </div>
                          <small>
                            下载中的临时分片以日志为准；中继模式统计已落盘分块。
                          </small>
                        </div>
                      )}
                      <div className="capability-row">
                        <span>能力验证</span>
                        {[
                          ["文本", "text"],
                          ["图像", "image"],
                          ["视频抽帧", "video"],
                          ["MTP", "mtp"],
                        ].map(([label, key]) => (
                          <span
                            key={key}
                            className={
                              overview.capabilities[key] ? "cap-yes" : "cap-no"
                            }
                          >
                            {overview.capabilities[key] ? (
                              <Check size={12} />
                            ) : (
                              <CircleHelp size={12} />
                            )}{" "}
                            {label} ·{" "}
                            {((key === "image" || key === "video") && !config.enable_vision) || (key === "mtp" && !config.enable_mtp)
                              ? "未启用"
                              : overview.capabilities[key] ? "实测通过" : "未验证"}
                          </span>
                        ))}
                      </div>
                      {model.error && <div className="error" role="alert" style={{ margin: "0 24px 16px" }}>{model.error}</div>}
                      <div className="model-actions">
                        <button
                          className="primary"
                          disabled={
                            busy ||
                            running ||
                            model.state === "starting" ||
                            pending
                          }
                          onClick={() =>
                            config.context_length > 32768
                              ? setConfirm({
                                  action: "start-trial",
                                  title: "执行大上下文启动试验？",
                                  text: "将使用当前配置重新检查资源并尝试启动。通过健康检查只证明服务加载成功，长文本容量仍需后续实测。",
                                })
                              : void operate("start")
                          }
                        >
                          <Play size={15} />
                          启动并加载
                        </button>
                        <button
                          disabled={busy}
                          onClick={() =>
                            setConfirm({
                              action: "stop",
                              title: "停止推理服务？",
                              text: "当前推理请求会被中断，模型占用的内存与显存将被释放。管理控制台仍可访问。",
                            })
                          }
                        >
                          <Square size={14} />
                          停止
                        </button>
                        <button
                          disabled={busy || pending}
                          onClick={() =>
                            setConfirm({
                              action: "restart",
                              title: "重新启动模型？",
                              text: "当前请求将中断。重新启动会再次检查权重和可用资源。",
                            })
                          }
                        >
                          <RotateCw size={15} />
                          重启
                        </button>
                        <span className="action-divider" />
                        <button
                          disabled={busy || pending || running}
                          onClick={() =>
                            setConfirm({
                              action: "download",
                              title: "下载固定版本模型？",
                              text: `将从锁定仓库下载约 ${size(totalBytes)} 权重，并执行 SHA256 校验。已有文件与断点将保留。`,
                            })
                          }
                        >
                          <ArrowDownToLine size={15} />
                          下载
                        </button>
                        <button
                          disabled={busy || pending || running}
                          onClick={() => void operate("verify")}
                        >
                          <FileCheck2 size={15} />
                          校验
                        </button>
                        <button onClick={() => setTab("logs")}>
                          <Terminal size={15} />
                          日志
                        </button>
                        <button
                          className="icon-button"
                          aria-label="复制 API 地址"
                          onClick={async () => {
                            try {
                              const address = `${location.origin}/v1`;
                              setNotice(await copyAddress(address) ? "API 地址已复制。" : `API 地址：${address}`);
                            } catch {
                              setNotice(`API 地址：${location.origin}/v1`);
                            }
                          }}
                        >
                          <Clipboard size={15} />
                        </button>
                      </div>
                      <div className="model-footer">
                        <span>
                          <Activity size={12} />
                          累计输入{" "}
                          {overview.metrics.input_tokens?.toLocaleString() ??
                            "—"}{" "}
                          / 输出{" "}
                          {overview.metrics.output_tokens?.toLocaleString() ??
                            "—"}{" "}
                          tokens
                        </span>
                        <div>
                          <button
                            onClick={() =>
                              setConfirm({
                                action: "clear-cache",
                                title: "清理本项目缓存？",
                                text: "清理本项目专属推理缓存，需要先停止模型。权重和共享 Hugging Face 缓存不会被删除。",
                              })
                            }
                          >
                            清理缓存
                          </button>
                          <button
                            className="danger-link"
                            onClick={() =>
                              setConfirm({
                                action: "delete",
                                title: "删除模型登记？",
                                text: "仅删除管理台登记，模型文件保留在服务器。需要先停止所有本项目模型任务。",
                              })
                            }
                          >
                            <Trash2 size={12} />
                            删除登记
                          </button>
                        </div>
                      </div>
                    </section>
                  ) : (
                    <div className="empty">
                      <Layers3 />
                      <h3>尚未登记模型</h3>
                      <button onClick={() => setTab("config")}>
                        登记 Qwen4 模型
                      </button>
                    </div>
                  )}
                  {!overview.budget?.allowed && overview.budget && !["running", "starting", "stopping"].includes(model?.state) && (
                    <div className="budget-note">
                      <ShieldCheck size={19} />
                      <div>
                        <strong>启动资源检查未通过</strong>
                        <p>{overview.budget.reasons.join("；")}</p>
                        <small>
                          预算按 PLE 在 CPU、其余权重在 GPU
                          计算；实际峰值需要启动实测。
                        </small>
                      </div>
                    </div>
                  )}
                  <section className="bottom-grid">
                    <div className="panel">
                      <div className="section-heading">
                        <h3>系统内存明细</h3>
                        <span className="muted">Linux / 实时采集</span>
                      </div>
                      <div className="memory-details">
                        <Metric
                          label="Active"
                          value={size(overview.system.memory.active)}
                        />
                        <Metric
                          label="Free"
                          value={size(overview.system.memory.free)}
                        />
                        <Metric
                          label="Wired"
                          value={
                            overview.system.memory.wired == null
                              ? "不支持"
                              : size(overview.system.memory.wired)
                          }
                        />
                        <Metric
                          label="Swap"
                          value={size(overview.system.memory.swap_used)}
                        />
                      </div>
                    </div>
                    <div className="panel">
                      <div className="section-heading">
                        <h3>最近事件</h3>
                        <button
                          className="text-button"
                          onClick={() => setTab("logs")}
                        >
                          查看日志 <ArrowUpRight size={12} />
                        </button>
                      </div>
                      <div className="events">
                        {overview.events.length ? (
                          overview.events.slice(0, 3).map((event: any) => (
                            <div key={event.id}>
                              <time>
                                {new Date(event.at * 1000).toLocaleTimeString(
                                  "zh-CN",
                                  { hour12: false },
                                )}
                              </time>
                              <span>{event.message}</span>
                            </div>
                          ))
                        ) : (
                          <p className="muted">
                            暂无事件。启动、下载与配置操作将在此记录。
                          </p>
                        )}
                      </div>
                    </div>
                  </section>
                </>
              )}
              {tab === "config" && (
                <Config
                  initial={config}
                  support={overview.parameter_support}
                  autostartStatus={overview.autostart}
                  onSaved={async () => {
                    setNotice("配置已保存。");
                    await refresh();
                  }}
                  onError={setError}
                />
              )}
              {tab === "logs" && <Logs />}
              {tab === "chat" && <Chat config={config} ready={running} />}
              {tab === "generation" && <Generation />}
              <footer>
                <span>
                  <span className="status-dot" />{" "}
                  {last
                    ? `最近更新 ${last.toLocaleTimeString("zh-CN", { hour12: false })}`
                    : "等待采集"}{" "}
                  · 指标来自服务器实测
                </span>
                <span>
                  YUANLING CONSOLE <span className="version">v0.1.0</span>
                </span>
              </footer>
            </>
          )}
        </div>
      </main>
      {confirm && (
        <div className="modal-backdrop">
          <section
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="confirm-title"
          >
            <button
              className="modal-close icon-button"
              aria-label="关闭确认"
              onClick={() => setConfirm(null)}
            >
              <X size={18} />
            </button>
            <ShieldCheck className="accent" size={28} />
            <h2 id="confirm-title">{confirm.title}</h2>
            <p>{confirm.text}</p>
            <div>
              <button onClick={() => setConfirm(null)}>取消</button>
              <button
                className="primary"
                onClick={() => void operate(confirm.action)}
              >
                确认操作
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}

/** 配置页面只提交已实现字段；只读限制与实验状态明确可见。 */
function Config({
  initial,
  support,
  autostartStatus,
  onSaved,
  onError,
}: {
  initial: any;
  support: any;
  autostartStatus: any;
  onSaved: () => void;
  onError: (value: string) => void;
}) {
  const [value, setValue] = useState<any>(initial);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    setValue(initial);
  }, [JSON.stringify(initial)]);
  if (!value)
    return (
      <div className="panel">
        <p>模型登记已删除，可重新登记默认配置。</p>
        <button
          onClick={async () => {
            try {
              await api("/api/config", "PUT", {});
              onSaved();
            } catch (e) {
              onError((e as Error).message);
            }
          }}
        >
          登记默认模型
        </button>
      </div>
    );
  /** 更新受控表单字段，数值类型在提交前保持为数字。 */
  function field(name: string, next: any) {
    setValue((old: any) => {
      const changedMode = name === "reasoning_effort" && (old.reasoning_effort === "none") !== (next === "none");
      const sampling = changedMode ? (next === "none" ? { temperature: 0.7, top_p: 0.8, presence_penalty: 1.5 } : { temperature: 1, top_p: 0.95, presence_penalty: 0 }) : {};
      return { ...old, ...sampling, [name]: next };
    });
  }
  /** 保存完整白名单配置；后台校验运行状态与资源相关边界。 */
  async function save(event: FormEvent) {
    event.preventDefault();
    if (value.auto_start && !initial?.auto_start && !window.confirm("启用用户级开机启动？开机先启动管理台，再检查资源并尝试加载已校验的模型。不会自动下载权重或停止其他任务。")) return;
    setSaving(true);
    try {
      await api("/api/config", "PUT", value);
      onSaved();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }
  const numbers = [
    ["context_length", "上下文长度", 1024, 1048576],
    ["max_output", "最大输出 Token", 1, 32768],
    ["batch_size", "批处理大小", 32, 2048],
    ["threads", "CPU 线程", 1, 32],
    ["gpu_device", "GPU 设备编号", 0, 15],
    ["gpu_layers", "GPU 卸载层数", 0, 99],
    ["temperature", "Temperature", 0, 2],
    ["top_p", "Top P", 0.01, 1],
    ["top_k", "Top K", 0, 200],
    ["presence_penalty", "Presence penalty", -2, 2],
    ["video_max_seconds", "视频最长时长（秒）", 1, 30],
    ["video_frames", "视频抽帧数量", 1, 8],
  ];
  return (
    <form onSubmit={save} className="config-form">
      <section className="panel">
        <div className="section-heading">
          <h2>模型与服务</h2>
          <span className="tag">停止后可修改</span>
        </div>
        <div className="form-grid">
          <label>
            模型名称
            <input
              value={value.name}
              onChange={(e) => field("name", e.target.value)}
              maxLength={80}
            />
          </label>
          <label>
            后端端口
            <input
              type="number"
              value={value.port}
              min={1024}
              max={65535}
              onChange={(e) => field("port", Number(e.target.value))}
            />
          </label>
          <label className="full">
            真实模型 ID
            <input value={value.model_id} readOnly />
          </label>
          <label className="full">
            模型路径（相对模型根目录）
            <input
              value={value.model_path}
              onChange={(e) => field("model_path", e.target.value)}
            />
          </label>
          <label>
            推理后端
            <input value={value.backend} readOnly />
          </label>
          <label>
            量化类型
            <input value={value.quantization} readOnly />
          </label>
        </div>
      </section>
      <section className="panel">
        <div className="section-heading">
          <h2>推理参数</h2>
          <span className="muted">原生上下文 1,048,576</span>
        </div>
        <p className="muted">
          默认上下文 32768。65536、131072、262144
          和自定义大上下文均需单独启动验证，不能直接当作已支持。
        </p>
        <div className="context-presets">
          {[32768, 65536, 131072, 262144].map((n) => (
            <button
              type="button"
              key={n}
              className={value.context_length === n ? "active" : ""}
              onClick={() => field("context_length", n)}
            >
              {n.toLocaleString()}
            </button>
          ))}
        </div>
        <div className="form-grid">
          {numbers.map(([key, label, min, max]) => (
            <label key={key}>
              {label}
              <input
                type="number"
                min={min}
                max={max}
                step={
                  ["temperature", "top_p", "presence_penalty"].includes(
                    key as string,
                  )
                    ? 0.01
                    : 1
                }
                value={value[key]}
                onChange={(e) => field(key as string, Number(e.target.value))}
              />
            </label>
          ))}
          <label>
            Reasoning effort
            <select
              value={value.reasoning_effort}
              onChange={(e) => field("reasoning_effort", e.target.value)}
            >
              {["none", "low", "high", "xhigh"].map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label>
            KV Cache
            <input readOnly value="f16（其他类型未验证）" />
          </label>
        </div>
        <label className="check-label">
          <input
            type="checkbox"
            checked={value.enable_vision}
            onChange={(e) => field("enable_vision", e.target.checked)}
          />
          启用视觉编码器（实验配置，须独立图片实测）
        </label>
        <label className="check-label">
          <input
            type="checkbox"
            checked={value.enable_mtp}
            onChange={(e) => field("enable_mtp", e.target.checked)}
          />
          启用内置 MTP（实验配置，最多 2 个草稿 Token）
        </label>
        <label className="check-label">
          <input type="checkbox" checked={value.auto_start} disabled={!autostartStatus?.supported && !value.auto_start} onChange={(e) => field("auto_start", e.target.checked)}/>
          开机自动启动（用户级 systemd，默认关闭）
        </label>
        <p className="muted" style={{ marginTop: 10 }}>{autostartStatus?.reason ?? "正在检查开机条件"} · 实际单元：{autostartStatus?.enabled ? "已启用" : "未启用"}</p>
      </section>
      <section className="panel restrictions">
        <h2>当前能力边界</h2>
        {Object.entries(support).map(([key, message]) => (
          <div key={key}>
            <span>{key}</span>
            <p>{String(message)}</p>
          </div>
        ))}
        <div>
          <span>API Key / 监听地址</span>
          <p>
            在服务器 .env 中配置并重启网关。密钥不经管理 API
            返回，不显示在前端。
          </p>
        </div>
        <div>
          <span>视频限制</span>
          <p>
            仅内联 MP4，最长 30 秒、10 MiB、1920×1080；抽取至多 8
            帧，不含音轨，需独立语义验收。
          </p>
        </div>
      </section>
      <div className="save-row">
        <button className="primary" disabled={saving}>
          {saving ? (
            <LoaderCircle className="spin" size={15} />
          ) : (
            <Check size={15} />
          )}
          保存配置
        </button>
      </div>
    </form>
  );
}

/** 轮询固定种类日志；页面离开后停止轮询。 */
function Logs() {
  const [kind, setKind] = useState("model");
  const [text, setText] = useState("正在读取日志…");
  useEffect(() => {
    let active = true;
    const load = () =>
      api(`/api/logs?kind=${kind}`)
        .then((d) => {
          if (active) setText(d.text);
        })
        .catch((e) => {
          if (active) setText(e.message);
        });
    void load();
    const timer = window.setInterval(load, 3000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [kind]);
  return (
    <section className="panel logs-panel">
      <div className="section-heading">
        <div className="tab-buttons">
          {[
            ["model", "推理服务"],
            ["download", "下载与校验"],
            ["manager", "管理网关"],
            ["generation", "生成任务"],
            ["generation-download-image", "生图下载"],
            ["generation-download-video", "视频下载"],
            ["generation-install", "生成环境"],
          ].map(([id, label]) => (
            <button
              key={id}
              className={kind === id ? "active" : ""}
              onClick={() => setKind(id)}
            >
              {label}
            </button>
          ))}
        </div>
        <span className="muted">每 3 秒更新 · 末尾 64 KiB</span>
      </div>
      <pre tabIndex={0}>{text}</pre>
    </section>
  );
}

/** 真实 SSE 对话；思考过程单独显示，取消时中止网络请求。 */
function Chat({ config, ready }: { config: any; ready: boolean }) {
  const [input, setInput] = useState("");
  const [output, setOutput] = useState("");
  const [reasoning, setReasoning] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [image, setImage] = useState<string | null>(null);
  const [video, setVideo] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  useEffect(() => () => abort.current?.abort(), []);
  /** 发送当前文本与可选 base64 图片，逐行处理 SSE。 */
  async function send(event: FormEvent) {
    event.preventDefault();
    if (!input.trim() || !config) return;
    setBusy(true);
    setError("");
    setOutput("");
    setReasoning("");
    abort.current = new AbortController();
    try {
      const content = video
        ? [
            { type: "input_video", input_video: { data: video.split(",")[1] } },
            { type: "text", text: input },
          ]
        : image
          ? [
              { type: "text", text: input },
              { type: "image_url", image_url: { url: image } },
            ]
          : input;
      const response = await fetch("/v1/chat/completions", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        signal: abort.current.signal,
        body: JSON.stringify({
          model: config.model_id,
          messages: [{ role: "user", content }],
          stream: true,
          max_tokens: Math.min(512, config.max_output),
          reasoning_effort: config.reasoning_effort,
        }),
      });
      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error?.message ?? data.detail);
      }
      const reader = response.body!.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let doneMarker = false;
      while (true) {
        const next = await reader.read();
        if (next.done) break;
        buffer += decoder.decode(next.value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop()!;
        for (const line of lines) {
          if (!line.startsWith("data: ")) continue;
          const data = line.slice(6);
          if (data === "[DONE]") {
            doneMarker = true;
            continue;
          }
          const chunk = JSON.parse(data);
          if (chunk.error) throw new Error(chunk.error.message);
          const delta = chunk.choices?.[0]?.delta;
          if (delta?.content) setOutput((old) => old + delta.content);
          if (delta?.reasoning_content)
            setReasoning((old) => old + delta.reasoning_content);
        }
      }
      if (!doneMarker) throw new Error("响应中途结束，未收到完成标记。");
    } catch (e) {
      setError(
        (e as Error).name === "AbortError"
          ? "已停止生成。"
          : (e as Error).message,
      );
    } finally {
      setBusy(false);
    }
  }
  /** 限制图片和MP4类型、大小；只在本地读入，不上传服务器文件路径。 */
  async function attach(file?: File) {
    if (!file) return;
    if (
      file.size > (file.type === "video/mp4" ? 10 : 5) * 2 ** 20 ||
      !["image/png", "image/jpeg", "image/webp", "video/mp4"].includes(
        file.type,
      )
    ) {
      setError("请选择小于 5 MiB 的 PNG/JPEG/WebP 图片或小于 10 MiB 的 MP4。");
      return;
    }
    const data = await new Promise<string>((ok, no) => {
      const reader = new FileReader();
      reader.onload = () => ok(String(reader.result));
      reader.onerror = no;
      reader.readAsDataURL(file);
    });
    if (file.type === "video/mp4") {
      setVideo(data);
      setImage(null);
    } else {
      setImage(data);
      setVideo(null);
    }
  }
  return (
    <section className="chat-layout">
      <div className="panel chat-info">
        <MessageSquare className="accent" size={22} />
        <h2>与本地模型对话</h2>
        <p>{config?.model_id ?? "尚未登记模型"}</p>
        <span className={`state ${ready ? "state-running" : ""}`}>
          <span />
          {ready ? "推理服务就绪" : "推理服务尚未就绪"}
        </span>
        <div>
          <span>接口</span>
          <code>/v1/chat/completions</code>
          <span>传输方式</span>
          <strong>SSE 流式响应</strong>
          <span>会话模式</span>
          <strong>单轮测试 · 最大 512 输出 Token</strong>
        </div>
        <small>
          图片需启用视觉并通过测试。
          <br />
          视频按时间抽取至多 8 帧，无音轨。MTP 未验证。
        </small>
      </div>
      <div className="panel chat-main">
        <div className="chat-output" aria-live="polite">
          {!output && !reasoning && !busy && (
            <div className="chat-empty">
              <Layers3 size={36} />
              <h3>从一个问题开始</h3>
              <p>输出由 166 上的真实模型生成。</p>
              <div>
                {["用三句话介绍你自己", "解释混合专家模型的工作原理"].map(
                  (p) => (
                    <button key={p} onClick={() => setInput(p)}>
                      {p}
                      <ArrowUpRight size={13} />
                    </button>
                  ),
                )}
              </div>
            </div>
          )}
          {reasoning && (
            <details>
              <summary>思考过程</summary>
              <pre>{reasoning}</pre>
            </details>
          )}
          {output && <div className="answer">{output}</div>}
          {busy && (
            <span className="generating">
              <LoaderCircle className="spin" size={14} />
              等待模型输出…
            </span>
          )}
        </div>
        {error && (
          <div role="alert" className="error">
            {error}
          </div>
        )}
        <form className="chat-input" onSubmit={send}>
          {image && (
            <div className="attachment">
              <img src={image} alt="已附加的输入图片" />
              <button
                type="button"
                aria-label="移除图片"
                onClick={() => setImage(null)}
              >
                <X size={14} />
              </button>
            </div>
          )}
          <div className="video-attachment">
            {video && (
              <>
                <Film size={14} />
                已附加 MP4 · 抽取至多 8 帧
                <button
                  type="button"
                  aria-label="移除视频"
                  onClick={() => setVideo(null)}
                >
                  <X size={14} />
                </button>
              </>
            )}
          </div>
          <textarea
            aria-label="输入对话内容"
            placeholder={ready ? "输入你的问题…" : "请先在模型概览启动推理服务"}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            maxLength={200000}
            rows={3}
          />
          <div>
            <label
              className={`upload-button ${!config?.enable_vision ? "disabled" : ""}`}
            >
              <ImagePlus size={17} />
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp"
                disabled={!config?.enable_vision || busy}
                onChange={(e) => void attach(e.target.files?.[0])}
              />
            </label>
            <label
              className={`upload-button ${!config?.enable_vision ? "disabled" : ""}`}
              title="MP4 视频抽帧（最多8帧）"
            >
              <Film size={17} />
              <input
                type="file"
                aria-label="附加 MP4 视频"
                accept="video/mp4"
                disabled={!config?.enable_vision || busy}
                onChange={(e) => void attach(e.target.files?.[0])}
              />
            </label>
            <span>视频以抽帧方式理解</span>
            {busy ? (
              <button type="button" onClick={() => abort.current?.abort()}>
                <Square size={15} />
                停止
              </button>
            ) : (
              <button className="primary" disabled={!ready || !input.trim()}>
                <Send size={15} />
                发送
              </button>
            )}
          </div>
        </form>
      </div>
    </section>
  );
}
