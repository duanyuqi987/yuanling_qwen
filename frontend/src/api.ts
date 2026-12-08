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
