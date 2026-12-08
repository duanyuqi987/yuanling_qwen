/** 在当前任务中有限等待真实下载，最多两小时；不会启动定时任务或改动模型。 */
import fs from 'node:fs/promises';
import path from 'node:path';
const root = path.resolve(import.meta.dirname, '..');
const env = Object.fromEntries((await fs.readFile(path.join(root, '.env.remote-access'), 'utf8')).split(/\r?\n/).filter(x => x.includes('=')).map(x => { const i = x.indexOf('='); return [x.slice(0, i), x.slice(i + 1)]; }));
const login = await fetch(env.MANAGER_URL + '/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password: env.ADMIN_PASSWORD }) });
if (!login.ok) throw new Error(`管理登录失败 ${login.status}`);
const cookie = login.headers.get('set-cookie').split(';')[0];
const started = Date.now();
while (Date.now() - started < 2 * 3600 * 1000) {
  const response = await fetch(env.MANAGER_URL + '/api/overview', { headers: { Cookie: cookie }, signal: AbortSignal.timeout(10000) });
  if (!response.ok) throw new Error(`读取状态失败 ${response.status}`);
  const data = await response.json();
  const download = data.model.download;
  const progress = download.progress;
  console.log(JSON.stringify({ at: new Date().toISOString(), state: download.state, percent: progress ? Number((progress.bytes / progress.total * 100).toFixed(2)) : null, verified: data.model.verified, memory_available_gib: Number((data.system.memory.available / 2 ** 30).toFixed(1)), budget_allowed: data.budget.allowed }));
  if (data.model.verified) { console.log('MODEL_DOWNLOAD_VERIFIED'); process.exit(0); }
  if (download.state === 'failed') { console.log('DOWNLOAD_FAILED'); process.exit(1); }
  await new Promise(resolve => setTimeout(resolve, 45000));
}
throw new Error('当前等待达到两小时上限，后台下载未被终止');
