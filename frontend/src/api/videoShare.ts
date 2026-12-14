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

export function videoShareUrl(value: string): string {
  const base = config.apiBaseUrl.replace(/\/+$/, "");
  return new URL(`${base}/share/${encodeURIComponent(value)}`, window.location.origin).href;
}
