import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { redeemVideoShare } from "@/api/videoShare";
import { Button } from "@/components/ui/button";

export function SharedVideoPage() {
  const { hash } = useLocation();
  return <SharedVideo key={hash} token={hash.slice(1)} />;
}

function SharedVideo({ token }: { token: string }) {
  const [state, setState] = useState<"idle" | "loading" | "unavailable" | "error" | "ready">(
    "idle",
  );
  const [url, setUrl] = useState<string | null>(null);
  const pending = useRef<AbortController | null>(null);

  useEffect(() => () => pending.current?.abort(), []);

  async function open() {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setState("loading");
    const result = await redeemVideoShare(token, controller.signal);
    if (controller.signal.aborted) return;
    setUrl(result.kind === "ready" ? result.url : null);
    setState(result.kind);
  }

  return (
    <main className="mx-auto max-w-4xl space-y-4 p-4">
      <h1 className="text-xl font-semibold">共有された動画</h1>
      {state === "ready" && url ? (
        <video
          controls
          playsInline
          src={url}
          aria-label="共有された動画のプレイヤー"
          className="max-h-[80svh] w-full bg-black"
          onError={() => {
            setUrl(null);
            setState("error");
          }}
        >
          お使いのブラウザは動画再生に対応していません。
        </video>
      ) : !token || state === "unavailable" ? (
        <p role="status">
          このリンクは無効か、有効期限が切れています。共有元に新しいリンクを依頼してください。
        </p>
      ) : (
        <>
          {state === "error" && (
            <p role="status">動画を読み込めませんでした。もう一度お試しください。</p>
          )}
          <Button onClick={() => void open()} disabled={state === "loading"}>
            {state === "loading" ? "準備中…" : state === "error" ? "再試行" : "動画を開く"}
          </Button>
        </>
      )}
    </main>
  );
}
