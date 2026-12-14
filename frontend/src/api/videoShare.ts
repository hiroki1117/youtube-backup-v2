import { z } from "zod";
import { config } from "./config";

export const SHARE_LIFETIMES = [
  { value: "5m", label: "5分" },
  { value: "1h", label: "1時間" },
  { value: "1d", label: "1日" },
  { value: "30d", label: "30日" },
] as const;

export type ShareLifetime = (typeof SHARE_LIFETIMES)[number]["value"];

const token = /^[A-Za-z0-9_-]{1,128}\.[0-9]{1,12}\.[a-f0-9]{64}\.[a-f0-9]{64}$/;
export const shareLinkSchema = z.object({
  token: z.string().regex(token),
  expires_at: z.iso.datetime(),
});
export type ShareLink = z.infer<typeof shareLinkSchema>;

const playback = z.object({ url: z.url({ protocol: /^https$/ }) });

export async function redeemVideoShare(
  value: string,
  signal?: AbortSignal,
): Promise<{ kind: "ready"; url: string } | { kind: "unavailable" | "error" }> {
  if (!token.test(value)) return { kind: "unavailable" };
  try {
    const response = await fetch(`${config.apiBaseUrl.replace(/\/+$/, "")}/shared-playback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: value }),
      credentials: "omit",
      cache: "no-store",
      referrerPolicy: "no-referrer",
      signal,
    });
    if (response.status === 404) return { kind: "unavailable" };
    if (!response.ok) return { kind: "error" };
    const data = playback.safeParse(await response.json());
    return data.success ? { kind: "ready", url: data.data.url } : { kind: "error" };
  } catch {
    return { kind: "error" };
  }
}
