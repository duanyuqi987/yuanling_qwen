/** 调用同源 API；会话使用 HttpOnly cookie，前端不读取推理密钥。 */
export async function api<T = any>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers:
      body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json();
  if (response.status === 401 && path !== "/api/login")
    window.dispatchEvent(new Event("yuanling:auth-expired"));
  if (!response.ok)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : (data.error?.message ?? JSON.stringify(data.detail ?? data)),
    );
  return data;
}

/** 将真实字节数转成人类可读值；未知数据统一显示短横线。 */
export function size(value: number | null | undefined) {
  if (value == null) return "—";
  if (value === 0) return "0 B";
  return `${(value / 2 ** 30).toFixed(1)} GiB`;
}

/** 在HTTPS或局域网HTTP下复制公开API地址；失败返回false，不把展示地址声称为已复制。 */
export async function copyAddress(address: string): Promise<boolean> {
  try {
    if (navigator.clipboard) { await navigator.clipboard.writeText(address); return true; }
  } catch { /* HTTP或浏览器权限限制时使用用户手势内的兼容路径。 */ }
  const focused = document.activeElement;
  const input = document.createElement("textarea");
  input.value = address; input.readOnly = true;
  input.style.position = "fixed"; input.style.opacity = "0";
  document.body.appendChild(input); input.select();
  try { return document.execCommand("copy"); }
  catch { return false; }
  finally { input.remove(); if (focused instanceof HTMLElement) focused.focus(); }
}
