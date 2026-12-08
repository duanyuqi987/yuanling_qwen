/** 通过本机可用网络并行读取固定 HF 文件，直接写入166，逐块持久化断点。 */
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REMOTE = '/home/ps/yuanling_qwen';
const CHUNK = 8 * 2 ** 20;

/** 在已认证 SSH 会话上执行固定内部命令，不接受任意用户命令输入。 */
function execute(ssh, command) {
  return new Promise((resolve, reject) => ssh.exec(command, (error, channel) => {
    if (error) return reject(error);
    let output = '';
    channel.on('data', b => output += b).stderr.on('data', b => output += b);
    channel.on('close', code => code === 0 ? resolve(output) : reject(new Error(output)));
  }));
}

/** 用现有会话中继锁定模型，内存中最多保留 concurrency 个8MiB分块。 */
export async function relayModel(ssh, { concurrency = 12, onProgress = () => {} } = {}) {
  const spec = JSON.parse(await fs.readFile(path.join(root, 'docs/model-manifest.json'), 'utf8'));
  const sftp = await new Promise((ok, no) => ssh.sftp((e, s) => e ? no(e) : ok(s)));
  const call = (method, ...args) => new Promise((ok, no) => sftp[method](...args, (e, value) => e ? no(e) : ok(value)));
  const read = async p => { const h = await call('open', p, 'r'); const chunks = []; let offset = 0; try { while (true) { const buffer = Buffer.alloc(65536); const n = await new Promise((ok, no) => sftp.read(h, buffer, 0, buffer.length, offset, (e, n) => e ? no(e) : ok(n))); if (!n) break; chunks.push(buffer.subarray(0, n)); offset += n; } return Buffer.concat(chunks).toString(); } finally { await call('close', h); } };
  const write = async (p, data) => { const h = await call('open', p, 'w'); try { const b = Buffer.from(data); await call('write', h, b, 0, b.length, 0); } finally { await call('close', h); } };
  const begin = JSON.parse(await execute(ssh, `cd ${REMOTE} && .venv/bin/python -c "import json; from backend import manager; print(json.dumps(manager.begin_relay()))"`));
  const jobId = begin.token;
  if (!/^[a-f0-9]{32}$/.test(jobId)) throw new Error('无效远程中继身份');
  const atomic = async (p, data) => { const temp = p + `.${jobId}.tmp`; await write(temp, JSON.stringify(data)); await new Promise((ok, no) => sftp.ext_openssh_rename(temp, p, e => e ? no(e) : ok())); };
  const state = { token: jobId, revision: spec.revision, heartbeat: Date.now() / 1000, file: '', bytes: 0, total: spec.files.reduce((n, f) => n + f.size, 0), complete: false };
  let completedBytes = 0;
  const controller = new AbortController();
  let cancelled = false;
  let stateWrite = Promise.resolve();
  const ownsJob = async () => {
    const record = JSON.parse(await read(REMOTE + '/run/download.json'));
    if (record.relay_job !== jobId) throw new Error('中继任务身份已变更');
    const lease = Number(await read(REMOTE + `/run/relay-${jobId}.lease`));
    if (!Number.isFinite(lease) || Date.now() / 1000 - lease > 12) throw new Error('远程中继看守已停止或磁盘保护触发');
  };
  const heartbeat = () => { state.heartbeat = Date.now() / 1000; stateWrite = stateWrite.then(async () => { await ownsJob(); await atomic(REMOTE + `/run/relay-${jobId}.json`, state); }); return stateWrite; };
  await heartbeat();
  const ticker = setInterval(async () => {
    try { await ownsJob(); await heartbeat(); }
    catch { cancelled = true; controller.abort(); }
  }, 5000);
  try {
    for (const file of spec.files) {
      const destination = REMOTE + '/models/qwen4/' + file.path;
      await execute(ssh, `mkdir -p ${path.posix.dirname(destination)}`);
      try { const info = await call('stat', destination); if (info.size === file.size) { completedBytes += file.size; state.bytes = completedBytes; continue; } } catch {}
      const partial = destination + '.relay.partial';
      const mapPath = destination + '.relay.json';
      let map;
      try { map = JSON.parse(await read(mapPath)); } catch { map = null; }
      if (!map || map.revision !== spec.revision || map.size !== file.size || map.chunk !== CHUNK) map = { revision: spec.revision, size: file.size, chunk: CHUNK, done: [] };
      const done = new Set(map.done);
      let h;
      try { h = await call('open', partial, 'r+'); } catch { h = await call('open', partial, 'w+'); done.clear(); }
      await call('fsetstat', h, { size: file.size });
      const count = Math.ceil(file.size / CHUNK);
      let cursor = 0;
      let mapWrite = Promise.resolve();
      const progress = () => { state.file = file.path; state.bytes = completedBytes + [...done].reduce((n, i) => n + Math.min(CHUNK, file.size - i * CHUNK), 0); onProgress({ ...state, percent: state.bytes / state.total * 100 }); };
      progress();
      const worker = async () => {
        while (cursor < count) {
          if (cancelled) throw new Error('中继任务已取消或SSH连接中断；分块断点保留');
          const i = cursor++;
          if (done.has(i)) continue;
          const start = i * CHUNK, end = Math.min(file.size, start + CHUNK) - 1;
          let buffer;
          for (let attempt = 0; attempt < 8; attempt++) {
            try {
              const response = await fetch(`https://huggingface.co/${spec.repo}/resolve/${spec.revision}/${file.path}`, { headers: { Range: `bytes=${start}-${end}` }, signal: AbortSignal.any([AbortSignal.timeout(120000), controller.signal]) });
              if (response.status !== 206 || response.headers.get('content-range') !== `bytes ${start}-${end}/${file.size}`) throw new Error(`分块响应不符：${response.status}`);
              buffer = Buffer.from(await response.arrayBuffer());
              if (buffer.length !== end - start + 1) throw new Error('分块长度不符');
              break;
            } catch (error) { if (cancelled || controller.signal.aborted || attempt === 7) throw error; await new Promise(ok => setTimeout(ok, Math.min(15000, 1000 * 2 ** attempt))); }
          }
          await ownsJob();
          await call('write', h, buffer, 0, buffer.length, start);
          done.add(i);
          mapWrite = mapWrite.then(() => atomic(mapPath, { ...map, done: [...done] }));
          await mapWrite;
          progress();
        }
      };
      try {
        const results = await Promise.allSettled(Array.from({ length: concurrency }, () => worker().catch(error => { controller.abort(); throw error; })));
        await mapWrite;
        const failed = results.find(r => r.status === 'rejected');
        if (failed) throw failed.reason;
      } finally { await call('close', h); }
      await call('rename', partial, destination);
      completedBytes += file.size;
      state.bytes = completedBytes;
      await heartbeat();
    }
    state.complete = true;
    await heartbeat();
    return { transferred: completedBytes, verification: '由166上的relay_guard执行完整SHA256，检查下载日志' };
  } catch (error) {
    state.error = String(error.message ?? error);
    await heartbeat().catch(() => {});
    throw error;
  } finally { clearInterval(ticker); sftp.end(); }
}

if (typeof process !== 'undefined' && process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const { Client } = await import('ssh2');
  let password = process.env.QWEN_SSH_PASSWORD;
  if (!password && process.argv.includes('--password-stdin')) {
    password = await new Promise(resolve => { let value = ''; process.stdin.setEncoding('utf8'); process.stdin.on('data', chunk => value += chunk); process.stdin.on('end', () => resolve(value.trim())); });
  }
  if (!password) throw new Error('请通过环境变量 QWEN_SSH_PASSWORD 临时传入SSH密码');
  const ssh = new Client();
  await new Promise((ok, no) => ssh.once('ready', ok).once('error', no).connect({ host: '192.168.35.166', username: 'ps', password, hostHash: 'sha256', hostVerifier: hash => hash === '49437ec372199b6a2fdd40063bee4b74a0aa7b741745f1fdf99bdda31b84e58c', keepaliveInterval: 10000 }));
  try { console.log(await relayModel(ssh, { concurrency: 32, onProgress: p => console.log(`${p.percent.toFixed(1)}% ${p.file}`) })); } finally { ssh.end(); }
}
