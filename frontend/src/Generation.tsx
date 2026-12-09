import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowDownToLine, Film, ImagePlus, LoaderCircle, Play, Sparkles, X } from "lucide-react";
import { api, size } from "./api";
import "./generation.css";

type Mode = "text_to_image" | "text_to_video" | "image_to_video";
type ModelHealth = {
  repo: string;
  total_bytes: number;
  downloaded_bytes: number;
  verified: boolean;
  downloading: boolean;
  runtime_ready: boolean;
};
type Job = {
  id: string;
  mode: Mode;
  kind: "image" | "video";
  prompt: string;
  status: "queued" | "running" | "cancelling" | "cancelled" | "succeeded" | "failed";
  created: number;
  gpu: number | null;
  seed: number;
  message: string | null;
  progress: { stage: string; completed: number | null; total: number | null } | null;
  result: { url: string; width: number; height: number; fps: number | null; frames: number | null; elapsed_seconds: number } | null;
};
type GenerationState = { models: Record<"image" | "video", ModelHealth>; jobs: Job[] };
type Reference = { name: string; data?: string; job?: string; url: string };

const modes: { id: Mode; name: string }[] = [
  { id: "text_to_image", name: "文生图" },
  { id: "text_to_video", name: "文生视频" },
  { id: "image_to_video", name: "图生视频" },
];
const sizes = {
  image: [
    ["1024x1024", "方图 · 1024 × 1024"],
    ["1024x576", "横图 · 1024 × 576"],
    ["576x1024", "竖图 · 576 × 1024"],
    ["512x512", "预览 · 512 × 512"],
  ],
  video: [
    ["640x384", "横屏预览 · 640 × 384"],
    ["384x640", "竖屏预览 · 384 × 640"],
    ["1280x720", "横屏 720p · 1280 × 720"],
    ["1280x704", "横屏高清 · 1280 × 704"],
    ["704x1280", "竖屏高清 · 704 × 1280"],
  ],
} as const;
const statusLabels: Record<Job["status"], string> = {
  queued: "排队中",
  running: "生成中",
  cancelling: "正在取消",
  cancelled: "已取消",
  succeeded: "已完成",
  failed: "生成失败",
};
const stageLabels: Record<string, string> = { loading: "加载模型", sampling: "生成画面", encoding: "保存作品" };

/** 显示模型文件和环境的实况，未完成校验时不能提交对应任务。 */
function ModelStatus({ name, model }: { name: string; model?: ModelHealth }) {
  const ready = model?.verified && model.runtime_ready;
  const status = !model ? "正在读取" : ready ? "可用" : model.verified ? "等待运行环境" :
    model.total_bytes === model.downloaded_bytes ? (model.downloading ? "校验中" : "等待校验通过") :
    model.downloading ? "权重传输中" : model.downloaded_bytes ? "下载未完成" : "待下载";
  return (
    <div className="gen-model">
      <div><strong>{name}</strong><span className={ready ? "accent" : "muted"}>{status}</span></div>
      {model && <small>{size(model.downloaded_bytes)} / {size(model.total_bytes)}</small>}
      {model && !model.verified && <progress aria-label={`${name} 下载进度`} value={model.downloaded_bytes} max={model.total_bytes} />}
    </div>
  );
}

/** 显示当前任务的真实进度和产物，预览和下载走同一个登录会话。 */
function Preview({ job, onUse }: { job?: Job; onUse: (job: Job) => void }) {
  if (!job) return <div className="gen-empty"><ImagePlus size={27} /><p>提交任务后可在这里预览作品。</p></div>;
  const result = job.result;
  if (result) {
    return (
      <>
        <div className="gen-media">
          {job.kind === "image"
            ? <img src={result.url} alt={job.prompt} />
            : <video key={job.id} controls playsInline preload="metadata" src={result.url} aria-label="生成的视频" />}
        </div>
        <div className="gen-result-info">
          <span>{result.width} × {result.height}{result.fps && result.frames ? ` · ${(result.frames / result.fps).toFixed(1)} 秒 · ${result.fps} 帧/秒` : ""}</span>
          <span>用时 {Math.round(result.elapsed_seconds)} 秒 · 种子 {job.seed}</span>
        </div>
        <div className="gen-actions">
          <a className="gen-download" href={`${result.url}?download=true`}><ArrowDownToLine size={15} />下载{job.kind === "image" ? "图片" : "视频"}</a>
          {job.kind === "image" && <button type="button" onClick={() => onUse(job)}><Film size={15} />用此图生成视频</button>}
        </div>
      </>
    );
  }
  const progress = job.progress;
  return (
    <div className="gen-empty" role="status">
      {job.status === "running" ? <LoaderCircle size={27} className="spin" /> : <Film size={27} />}
      <strong>{progress ? stageLabels[progress.stage] : statusLabels[job.status]}</strong>
      {progress?.total && progress.completed != null && (
        <div className="gen-step">
          <progress value={progress.completed} max={progress.total} aria-label="采样进度" />
          <small>{progress.completed} / {progress.total} 步</small>
        </div>
      )}
      <p>{job.message ?? (job.status === "queued" ? "等待前序任务结束或服务器资源可用。" : job.prompt)}</p>
    </div>
  );
}

/** 按模式提交固定参数，轮询服务器队列并保留可查看的最近作品。 */
export default function Generation() {
  const [mode, setMode] = useState<Mode>("text_to_image");
  const [preset, setPreset] = useState("1024x1024");
  const [frames, setFrames] = useState(49);
  const [seed, setSeed] = useState("");
  const [prompt, setPrompt] = useState("");
  const [reference, setReference] = useState<Reference | null>(null);
  const [data, setData] = useState<GenerationState | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [fetchError, setFetchError] = useState("");
  const [actionError, setActionError] = useState("");
  const reader = useRef<FileReader | null>(null);
  const promptInput = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    let mounted = true;
    let timer: number;
    const refresh = async () => {
      try {
        const actual = await api<GenerationState>("/api/generation");
        if (mounted) { setData(actual); setFetchError(""); }
      } catch (e) {
        if (mounted) setFetchError((e as Error).message);
      } finally {
        if (mounted) timer = window.setTimeout(refresh, 2500);
      }
    };
    void refresh();
    return () => { mounted = false; window.clearTimeout(timer); reader.current?.abort(); };
  }, []);

  /** 切换模式时重置不兼容的分辨率预设。 */
  function changeMode(next: Mode) {
    if (next === mode) return;
    if (next !== "image_to_video") reader.current?.abort();
    setMode(next);
    setPreset(next === "text_to_image" ? "1024x1024" : "640x384");
    setActionError("");
  }

  /** 读取有界参考图供本地预览和同源上传。 */
  function chooseFile(file?: File) {
    if (!file) return;
    reader.current?.abort();
    setReference(null);
    if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 8 * 2 ** 20) {
      setActionError("参考图须为不超过 8 MiB 的 PNG、JPEG 或 WebP。");
      return;
    }
    const next = new FileReader();
    reader.current = next;
    next.onload = () => {
      const url = String(next.result);
      setReference({ name: file.name, data: url, url });
    };
    next.onerror = () => setActionError("无法读取这张参考图。");
    setActionError("");
    next.readAsDataURL(file);
  }

  /** 将已生成图片作为站内引用传给图生视频，不重复上传。 */
  function useImage(job: Job) {
    if (!job.result) return;
    reader.current?.abort();
    changeMode("image_to_video");
    setReference({ job: job.id, url: job.result.url, name: "已生成图片" });
    promptInput.current?.focus();
  }

  /** 提交任务后选中它，排队和完成均以服务器状态为准。 */
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setActionError("");
    try {
      const job = await api<Job>("/api/generation", "POST", {
        mode, prompt, size: preset,
        frames: mode === "text_to_image" ? undefined : frames,
        seed: seed === "" ? undefined : Number(seed),
        image: mode === "image_to_video" ? reference?.data : undefined,
        source_job: mode === "image_to_video" ? reference?.job : undefined,
      });
      setSelected(job.id);
      setData((old) => old ? { ...old, jobs: [job, ...old.jobs.filter((item) => item.id !== job.id)] } : old);
    } catch (e) {
      setActionError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  /** 运行中的作业须确认停止；取消排队不会删除已生成的作品。 */
  async function cancel(job: Job) {
    if (job.status === "running" && !window.confirm("停止当前生成任务？本次进度将丢失。")) return;
    setBusy(true);
    setActionError("");
    try {
      const updated = await api<Job>(`/api/generation/${job.id}/cancel`, "POST");
      setData((old) => old ? { ...old, jobs: old.jobs.map((item) => item.id === updated.id ? updated : item) } : old);
    } catch (e) {
      setActionError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const jobs = data?.jobs ?? [];
  const current = jobs.find((job) => job.id === selected)
    ?? jobs.find((job) => job.status === "running" || job.status === "cancelling")
    ?? jobs[0];
  const kind = mode === "text_to_image" ? "image" : "video";
  const model = data?.models[kind];
  const ready = model?.verified && model.runtime_ready;
  const canCancel = current?.status === "queued" || current?.status === "running";
  return (
    <div className="generation-workspace">
      {(fetchError || actionError) && <div role="alert" className="error">{actionError || fetchError}</div>}
      <div className="gen-models">
        <ModelStatus name="Z-Image-Turbo · 图片" model={data?.models.image} />
        <ModelStatus name="Wan2.2 TI2V 5B · 视频" model={data?.models.video} />
      </div>
      <section className="panel gen-form-panel">
        <div className="section-heading"><h2><Sparkles size={17} className="accent" />新建生成任务</h2></div>
        <div className="gen-modes" aria-label="生成模式">
          {modes.map((item) => <button type="button" key={item.id} aria-pressed={item.id === mode} onClick={() => changeMode(item.id)}>{item.name}</button>)}
        </div>
        <form className="gen-form" onSubmit={submit}>
          <label>提示词
            <textarea ref={promptInput} rows={4} maxLength={2000} required placeholder={
              mode === "image_to_video" ? "描述参考图中的主体怎样运动、镜头怎样变化…" : "描述想生成的画面、光线和风格…"
            } value={prompt} onChange={(e) => setPrompt(e.target.value)} />
          </label>
          {mode === "image_to_video" && (
            <div className="gen-reference">
              {reference ? (
                <>
                  <img src={reference.url} alt="参考图预览" />
                  <span>{reference.name}</span>
                  <button type="button" aria-label="移除参考图" onClick={() => setReference(null)}><X size={15} /></button>
                </>
              ) : (
                <label>参考图
                  <input required type="file" accept="image/png,image/jpeg,image/webp" onChange={(e) => chooseFile(e.target.files?.[0])} />
                </label>
              )}
              <small>PNG、JPEG 或 WebP，最多 8 MiB。按目标比例裁切。</small>
            </div>
          )}
          <div className="gen-fields">
            <label>分辨率<select value={preset} onChange={(e) => setPreset(e.target.value)}>
              {sizes[kind].map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select></label>
            {kind === "video" && <label>时长<select value={frames} onChange={(e) => setFrames(Number(e.target.value))}>
              <option value={17}>约 0.7 秒</option>
              <option value={49}>约 2 秒</option>
              <option value={121}>约 5 秒</option>
            </select></label>}
            <label>随机种子<input type="number" min="0" max="4294967295" step="1" placeholder="自动" value={seed} onChange={(e) => setSeed(e.target.value)} /></label>
          </div>
          <div className="gen-submit">
            <button type="submit" className="primary" disabled={!ready || busy || !prompt.trim() || (mode === "image_to_video" && !reference)}>
              <Play size={15} />提交生成
            </button>
            <small>{ready ? (kind === "video" ? "单任务排队 · MP4 · 无音轨" : "单任务排队 · PNG") : "权重和运行环境就绪后可提交"}</small>
          </div>
        </form>
      </section>
      <section className="panel gen-preview-panel">
        <div className="section-heading"><h2>作品预览</h2>{current && <span className={current.status === "succeeded" ? "accent" : "muted"}>{statusLabels[current.status]}</span>}</div>
        <Preview job={current} onUse={useImage} />
        {canCancel && <button type="button" disabled={busy} onClick={() => void cancel(current)}>取消任务</button>}
      </section>
      <section className="panel gen-jobs">
        <div className="section-heading"><h2>最近任务</h2></div>
        {!jobs.length && <p className="muted">暂无生成任务。</p>}
        {jobs.map((job) => (
          <button type="button" className="gen-job" key={job.id} aria-pressed={current?.id === job.id} onClick={() => setSelected(job.id)}>
            {job.kind === "image" ? <ImagePlus size={16} /> : <Film size={16} />}
            <span><strong>{job.prompt}</strong><small>{modes.find((item) => item.id === job.mode)?.name} · {new Date(job.created * 1000).toLocaleTimeString("zh-CN", { hour12: false })}</small></span>
            <small className={job.status === "succeeded" ? "accent" : "muted"}>{statusLabels[job.status]}</small>
          </button>
        ))}
      </section>
    </div>
  );
}
