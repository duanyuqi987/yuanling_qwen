/** 验证真实部署中的浏览器SSE、图片和视频抽帧流程；不使用模型模拟响应。 */
import { chromium } from '@playwright/test';
import fs from 'node:fs/promises';
import path from 'node:path';
const root = path.resolve(import.meta.dirname, '..');
const env = Object.fromEntries((await fs.readFile(path.join(root, '.env.remote-access'), 'utf8')).split(/\r?\n/).filter(x => x.includes('=')).map(x => { const i = x.indexOf('='); return [x.slice(0, i), x.slice(i + 1)]; }));
const browser = await chromium.launch({ channel: 'chrome', headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
const errors = [];
page.on('pageerror', error => errors.push(error.message));
await page.goto(env.MANAGER_URL);
await page.getByLabel('管理密码', { exact: true }).fill(env.ADMIN_PASSWORD);
await page.getByRole('button', { name: '进入控制台' }).click();
await page.getByRole('button', { name: '对话测试', exact: true }).click();
const answers = {};
/** 提交真实浏览器消息，并等待SSE结束后读取页面渲染的最终内容。 */
async function ask(name, prompt) {
  await page.getByLabel('输入对话内容').fill(prompt);
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await page.getByRole('button', { name: '发送', exact: true }).waitFor({ timeout: 120000 });
  const alert = page.locator('.chat-main [role="alert"]');
  if (await alert.count()) throw new Error(await alert.textContent());
  answers[name] = (await page.locator('.answer').textContent()).trim();
}
await ask('text', '2加2等于几？只回答数字。');
if (answers.text !== '4') throw new Error('浏览器真实文本输出不符合预期');
await page.locator('input[type="file"][accept="image/png,image/jpeg,image/webp"]').setInputFiles(path.join(root, 'data/qa-red.png'));
await page.getByAltText('已附加的输入图片').waitFor();
await ask('image', '这张图片主要是什么颜色？只回答颜色。');
if (!answers.image.includes('红')) throw new Error('浏览器真实图片输出不符合预期');
await page.getByLabel('附加 MP4 视频', { exact: true }).setInputFiles(path.join(root, 'data/qa-red.mp4'));
await page.getByText('已附加 MP4 · 抽取至多 8 帧').waitFor();
await ask('video_frames', '这个视频的画面主要是什么颜色？只回答颜色。');
if (!answers.video_frames.includes('红')) throw new Error('浏览器真实视频抽帧输出不符合预期');
await page.screenshot({ path: path.join(root, 'docs/screenshots/chat-verified.png'), fullPage: true });
await page.getByRole('button', { name: '模型概览', exact: true }).click();
await page.getByRole('heading', { name: '本地模型管理', exact: true }).waitFor();
await page.screenshot({ path: path.join(root, 'docs/screenshots/console-running.png'), fullPage: true });
const result = { at: new Date().toISOString(), url: env.MANAGER_URL, answers, errors, fixture: '合成红色PNG与2秒MP4；视频为至多8帧，无音轨' };
await fs.writeFile(path.join(root, 'docs/browser-inference-qa.json'), JSON.stringify(result, null, 2));
console.log(JSON.stringify(result, null, 2));
await browser.close();
if (errors.length) process.exitCode = 1;
