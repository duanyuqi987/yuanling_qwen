/** 使用真实部署执行登录、导航、配置与响应式检查，凭据只从私有文件读取。 */
import { chromium } from "@playwright/test";
import fs from "node:fs/promises";
import path from "node:path";
const root = path.resolve(import.meta.dirname, "..");
const values = Object.fromEntries(
  (await fs.readFile(path.join(root, ".env.remote-access"), "utf8"))
    .split(/\r?\n/)
    .filter((x) => x.includes("="))
    .map((x) => {
      const i = x.indexOf("=");
      return [x.slice(0, i), x.slice(i + 1)];
    }),
);
const browser = await chromium.launch({ channel: "chrome", headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
const failures = [];
page.on("pageerror", (error) => failures.push(error.message));
await fs.mkdir(path.join(root, "docs/screenshots"), { recursive: true });
await page.goto(values.MANAGER_URL);
await page.getByLabel("管理密码", { exact: true }).fill("invalid-password");
await page.getByRole("button", { name: "进入控制台" }).click();
await page.getByRole("alert").filter({ hasText: "管理密码错误" }).waitFor();
await page.getByLabel("管理密码", { exact: true }).fill(values.ADMIN_PASSWORD);
await page.getByRole("button", { name: "进入控制台" }).click();
await page
  .getByRole("heading", { name: "本地模型管理", exact: true })
  .waitFor();
await page.getByText("模型工作区", { exact: false }).waitFor();
await page.screenshot({
  path: path.join(root, "docs/screenshots/console-desktop.png"),
  fullPage: true,
});
const overview = await page.request.get(values.MANAGER_URL + "/api/overview");
const data = await overview.json();
if (data.model?.ready && await page.getByText('启动资源检查未通过', { exact: true }).count()) failures.push('running model shows a prospective startup budget warning');
await page.getByRole('button', { name: '复制 API 地址', exact: true }).click();
await page.getByRole('status').filter({ hasText: 'API 地址' }).waitFor();
if (JSON.stringify(data).includes(values.API_KEY))
  failures.push("API Key exposed in overview");
await page.getByRole("button", { name: "停止", exact: true }).click();
await page.getByRole("dialog").waitFor();
await page.getByRole("button", { name: "取消", exact: true }).click();
await page.getByRole("button", { name: "模型配置", exact: true }).click();
await page.getByLabel("模型名称", { exact: true }).waitFor();
await page.getByRole("button", { name: "65,536", exact: true }).click();
if (
  (await page.getByLabel("上下文长度", { exact: true }).inputValue()) !==
  "65536"
)
  failures.push("context preset did not update");
// 不保存此实验配置，不改变实际部署的保守默认上下文。
await page.getByRole("button", { name: "运行日志", exact: true }).click();
await page.getByRole("button", { name: "下载与校验", exact: true }).click();
await page.locator("pre").filter({ hasText: /repo=|SHA256|中继下载|任务结束/ }).waitFor();
await page.getByRole("button", { name: "对话测试", exact: true }).click();
await page.getByLabel("输入对话内容").fill("你好");
if (
  !data.model?.ready &&
  (await page.getByRole("button", { name: "发送", exact: true }).isEnabled())
)
  failures.push("send enabled while model not ready");
await page.getByRole("button", { name: "模型概览", exact: true }).click();
for (const width of [768, 375]) {
  await page.setViewportSize({ width, height: 1000 });
  await page.screenshot({
    path: path.join(root, `docs/screenshots/console-${width}.png`),
    fullPage: true,
  });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > innerWidth + 1,
  );
  if (overflow) failures.push(`horizontal overflow at ${width}px`);
}
await page.setViewportSize({ width: 1440, height: 1000 });
await page.getByRole("button", { name: "退出登录", exact: true }).click();
await page
  .getByRole("heading", { name: "登录模型控制台", exact: true })
  .waitFor();
const result = {
  url: values.MANAGER_URL,
  at: new Date().toISOString(),
  browser: "headless Chrome",
  checks: [
    "invalid login",
    "valid login",
    "real overview",
    "secret redaction", "copy API address",
    "confirmation cancel",
    "config preset",
    "logs",
    "chat readiness",
    "responsive 1440/768/375",
    "logout",
  ],
  failures,
};
await fs.writeFile(
  path.join(root, "docs/browser-qa.json"),
  JSON.stringify(result, null, 2),
);
console.log(JSON.stringify(result, null, 2));
await browser.close();
if (failures.length) process.exitCode = 1;
