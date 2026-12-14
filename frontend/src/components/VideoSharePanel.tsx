import { useId, useRef, useState, type FormEvent } from "react";
import { apiClient } from "@/api/client";
import { SHARE_LIFETIMES, videoShareUrl, type ShareLifetime } from "@/api/videoShare";
import { Button } from "@/components/ui/button";

export function VideoSharePanel({ videoId }: { videoId: string }) {
  const selectId = useId();
  const [lifetime, setLifetime] = useState<ShareLifetime>("5m");
  const [link, setLink] = useState<{ url: string; expiresAt: string; shareId: string } | null>(
    null,
  );
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const input = useRef<HTMLInputElement>(null);

  async function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    const result = await apiClient.createVideoShare(videoId, lifetime);
    setBusy(false);
    if (result.kind !== "ok") {
      setMessage("共有リンクを発行できませんでした。時間をおいて再度お試しください。");
      return;
    }
    setLink({
      url: videoShareUrl(result.data.token),
      expiresAt: result.data.expires_at,
      shareId: result.data.share_id,
    });
    setMessage("共有リンクを発行しました。");
  }

  async function revoke() {
    if (!link || busy) return;
    setBusy(true);
    const result = await apiClient.revokeVideoShare(videoId, link.shareId);
    setBusy(false);
    if (result.kind !== "ok") {
      setMessage("リンクを無効にできませんでした。時間をおいて再度お試しください。");
      return;
    }
    setLink(null);
    setMessage("共有リンクを無効にしました。");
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
          共有リンクを発行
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
            <Button type="button" variant="outline" disabled={busy} onClick={() => void revoke()}>
              このリンクを無効にする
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
