export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export function getTelegramInitData(): string {
  if (typeof window === "undefined") return "";
  const tgWebApp = (window as unknown as { Telegram?: { WebApp?: { initData?: string } } })
    .Telegram?.WebApp;
  return tgWebApp?.initData || "";
}

export async function apiRequest<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-Telegram-Init-Data": getTelegramInitData(),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.detail || "Ошибка запроса к серверу");
  }
  return data as T;
}
