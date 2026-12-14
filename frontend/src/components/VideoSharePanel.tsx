import { useId, useRef, useState, type FormEvent } from "react";
import { apiClient } from "@/api/client";
import { SHARE_LIFETIMES, type ShareLifetime } from "@/api/videoShare";
import { Button } from "@/components/ui/button";
import { ROUTES } from "@/lib/routes";

export function VideoSharePanel({ videoId }: { videoId: string }) {
  const selectId = useId();
  const [lifetime, setLifetime] = useState<ShareLifetime>("5m");
  const [link, setLink] = useState<{ url: string; expiresAt: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const input = useRef<HTMLInputElement>(null);

  async function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setLink(null);
    setMessage("");
    const result = await apiClient.createVideoShare(videoId, lifetime);
    setBusy(false);
    if (result.kind !== "ok") {
      setMessage(result.kind === "empty" ? "リンクを発行できませんでした。" : result.message);
      return;
    }
    // A fragment is not sent to the hosting service or included in HTTP referrers.
    const url = new URL(ROUTES.sharedVideo, window.location.origin);
    url.hash = result.data.token;
    setLink({ url: url.href, expiresAt: result.data.expires_at });
    setMessage("共有リンクを発行しました。");
  }

  async function copy() {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link.url);
      setMessage("共有リンクをコピーしました。");
    } catch {
      input.current?.focus();
      input.current?.select();
      setMessage("選択したリンクを手動でコピーしてください。");
    }
  }

  return (
    <details className="rounded-md border p-3">
      <summary className="cursor-pointer font-medium">動画を共有</summary>
      <p className="my-2 text-sm text-muted-foreground">
        リンクを知っている人はログインせずに動画を視聴・保存できます。共有する権利がある動画だけに使ってください。
      </p>
      <form className="flex flex-wrap items-center gap-2" onSubmit={(event) => void issue(event)}>
        <label htmlFor={selectId}>有効期間</label>
        <select
          id={selectId}
          className="rounded-md border bg-background px-2 py-1"
          disabled={busy}
          value={lifetime}
          onChange={(event) => {
            const next = SHARE_LIFETIMES.find(({ value }) => value === event.target.value);
            if (next) setLifetime(next.value);
          }}
        >
          {SHARE_LIFETIMES.map(({ value, label }) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <Button type="submit" variant="outline" disabled={busy}>
          {busy ? "発行中…" : "共有リンクを発行"}
        </Button>
      </form>
      {link && (
        <div className="mt-2 space-y-2">
          <p className="text-sm">
            有効期限：
            <time dateTime={link.expiresAt}>
              {new Date(link.expiresAt).toLocaleString("ja-JP")}
            </time>
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={input}
              aria-label="共有リンク"
              readOnly
              value={link.url}
              className="min-w-0 flex-1 rounded-md border bg-background px-2 py-1"
            />
            <Button type="button" variant="outline" onClick={() => void copy()}>
              コピー
            </Button>
          </div>
        </div>
      )}
      <p role="status" className="mt-2 text-sm">
        {message}
      </p>
    </details>
  );
}
