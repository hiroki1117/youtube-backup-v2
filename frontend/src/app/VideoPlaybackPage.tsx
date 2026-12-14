import { useEffect, useRef, useState, type MouseEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { CommentBackupPanel } from "@/components/CommentBackupPanel";
import { DeleteConfirmDialog } from "@/components/DeleteConfirmDialog";
import { YoutubeCommentList } from "@/components/YoutubeCommentList";
import { StatusView, type ViewState } from "@/components/StatusView";
import { VideoSharePanel } from "@/components/VideoSharePanel";
import { VideoDetail } from "@/components/VideoDetail";
import { VideoTitleEditor } from "@/components/VideoTitleEditor";
import { useCommentBackup } from "@/hooks/useCommentBackup";
import { useVideoDeletion } from "@/hooks/useVideoDeletion";
import { useVideoDownload } from "@/hooks/useVideoDownload";
import { useYoutubeComments } from "@/hooks/useYoutubeComments";
import { useVideoTitleEdit } from "@/hooks/useVideoTitleEdit";
import { useVideoPlayback, type PlaybackSource } from "@/hooks/useVideoPlayback";
import { ROUTES, resolveSearchReturn } from "@/lib/routes";
import { supportsCommentBackup } from "@/types/commentBackup";
import type { UploadStatus } from "@/types/video";

/**
 * 動画再生ページ（U6 video-playback / US6.1・US6.2・FR6・FR7・OQ2・A3）。
 * URL param `videoId` を読み、`useVideoPlayback` で詳細 + 署名 URL を取得して状態別に描画する。
 * complete かつ署名 URL 取得成功 → `<video controls src>`（直接参照。認証ヘッダなし=preflight 回避）+
 * ダウンロード + 詳細 + 一覧（検索結果から来たときは検索結果）へ戻るリンク。署名 URL 取得失敗（transport/CORS/期限切れ）→ error フォールバック
 * + 再試行（OQ2）。init/未存在 → 再生不可（再生/DL を出さない / A3）。
 *
 * 制御フローは discriminated union（PlaybackState / ViewState）で表現し、表示テキストで分岐しない。
 * アクセシビリティ: 表示時に見出しへフォーカスし、role/aria を付与する。
 * レイヤ境界: app 層。取得・DL ロジックは hooks（useVideoPlayback / useVideoDownload）へ委譲し、
 * 詳細表示は components（VideoDetail）へ委譲する。
 * 対応プラットフォームの complete 動画には、コメントのバックアップ欄（CommentBackupPanel）を出し、
 * 取得が一度でも完了していれば、バックアップしたコメントの一覧（YoutubeCommentList）も出す。
 * 削除（init は取り消し）もここから行える（スマホ幅の一覧では行に削除を出さないため）。成功したら一覧へ戻る。
 */

// 削除ボタンのラベル。処理中（init）の動画に対する削除は、バックアップの取り消しになる。
const REMOVE_LABEL: Record<UploadStatus, string> = {
  init: "取り消し",
  complete: "削除",
};

/** 署名 URL の取得状態（PlaybackSource）を StatusView の ViewState へ変換する。 */
function toSourceViewState(source: PlaybackSource): ViewState<string> {
  switch (source.status) {
    case "loading":
      return { status: "loading" };
    case "error":
      return { status: "error", message: source.message };
    case "ready":
      return { status: "ready", data: source.url };
  }
}

export function VideoPlaybackPage() {
  const { videoId } = useParams<{ videoId: string }>();
  const location = useLocation();
  const searchReturn = resolveSearchReturn(location.state);
  const playback = useVideoPlayback(videoId ?? "");
  const download = useVideoDownload();
  const navigate = useNavigate();
  const deletion = useVideoDeletion({
    // 削除した動画のページは残らないので、履歴を置き換えて一覧へ戻る（戻るで消えたページに来ない）。
    // 検索結果へは戻らない。検索用の複製への反映は遅れるので、消した動画が結果に残って見える。
    onDeleted: () => navigate(ROUTES.videos, { replace: true }),
  });
  const titleEdit = useVideoTitleEdit(videoId ?? "");
  const [isEditingTitle, setIsEditingTitle] = useState(false);
  const headingRef = useRef<HTMLHeadingElement>(null);

  // 表示時に見出しへフォーカスする（アクセシビリティ。ページ遷移でフォーカスを画面先頭へ移す）。
  useEffect(() => {
    headingRef.current?.focus();
  }, []);

  const state = playback.state;
  const loadedVideo = state.kind === "ready" || state.kind === "notPlayable" ? state.video : null;
  const headingText = loadedVideo?.title ?? "動画再生";
  // コメントは動画のバックアップが完了してから取得できる（backend は未完了を 409 にする）。
  const showComments = state.kind === "ready" && supportsCommentBackup(state.video.platform);
  const comments = useCommentBackup(videoId ?? "", showComments);
  // 完了時刻が変わる（再取得が完了する）たびに一覧を読み直す。
  const completedAt = comments.state.kind === "ready" ? comments.state.backup.completedAt : null;
  const commentList = useYoutubeComments(videoId ?? "", completedAt, showComments);

  // 検索結果は 1 つ前の履歴にあるので、ブラウザの「戻る」と同じく履歴を積まずに戻る。
  // 修飾キー付きのクリックは href のまま新しいタブ等で開く。
  const handleBack = (event: MouseEvent<HTMLAnchorElement>) => {
    const modified = event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;
    if (searchReturn !== null && !modified) {
      event.preventDefault();
      void navigate(-1);
    }
  };

  const saveTitle = async (title: string) => {
    const saved = await titleEdit.save(title);
    if (saved) {
      setIsEditingTitle(false);
    }
    return saved;
  };

  return (
    <section aria-label="動画再生" className="flex flex-col gap-4">
      {/* スマホでは動画を最上部に置くので、戻るリンクと動画に order-first を付ける（docs/mobile-ui.md）。
          見出しは読み上げの順序を保つため DOM では動画より前に置く。 */}
      <div className="max-md:order-first">
        <Link
          to={searchReturn ?? ROUTES.videos}
          onClick={handleBack}
          // 負のマージンで、周囲の余白を変えずにタップ領域だけを広げる。
          className="-my-3 inline-block py-3 text-sm text-muted-foreground hover:underline"
          data-testid="playback-back-link"
        >
          {searchReturn === null ? "← 一覧へ戻る" : "← 検索結果へ戻る"}
        </Link>
      </div>
      {loadedVideo !== null && isEditingTitle ? (
        <VideoTitleEditor
          title={loadedVideo.title}
          isSaving={titleEdit.isSaving}
          onSave={saveTitle}
          onCancel={() => setIsEditingTitle(false)}
        />
      ) : (
        <div className="flex items-start gap-2">
          <h2
            ref={headingRef}
            tabIndex={-1}
            className="min-w-0 flex-1 break-words text-lg font-semibold outline-hidden md:text-xl"
            data-testid="playback-heading"
          >
            {headingText}
          </h2>
          {loadedVideo !== null ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsEditingTitle(true)}
              aria-label="タイトルを編集"
              data-testid="title-edit-button"
            >
              編集
            </Button>
          ) : null}
        </div>
      )}

      {state.kind === "loading" && (
        <StatusView state={{ status: "loading" }} loadingLabel="動画情報を読み込んでいます...">
          {() => null}
        </StatusView>
      )}

      {state.kind === "notFound" && (
        <StatusView
          state={{ status: "empty", variant: "nodata" }}
          emptyMessage="動画が見つかりませんでした。"
        >
          {() => null}
        </StatusView>
      )}

      {state.kind === "error" && (
        <StatusView state={{ status: "error", message: state.message }} onRetry={playback.refetch}>
          {() => null}
        </StatusView>
      )}

      {state.kind === "notPlayable" && (
        <div className="space-y-4">
          <p
            role="status"
            className="rounded-md border border-muted bg-muted/30 p-4 text-sm text-muted-foreground"
          >
            この動画はまだ再生・ダウンロードできません（処理中）。
          </p>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              onClick={() => deletion.requestDelete(state.video)}
              aria-label={`${REMOVE_LABEL.init}: ${state.video.title}`}
              data-testid="playback-delete-button"
            >
              {REMOVE_LABEL.init}
            </Button>
          </div>
          <VideoDetail video={state.video} />
        </div>
      )}

      {state.kind === "ready" && (
        // スマホでは contents で子を section の並びに加え、プレイヤーだけ最上部へ動かす。
        <div className="contents md:flex md:flex-col md:gap-4">
          <div className="max-md:order-first max-md:-mx-4">
            <StatusView
              state={toSourceViewState(state.source)}
              onRetry={playback.refetch}
              loadingLabel="再生準備中..."
            >
              {(url) => (
                <video
                  controls
                  // iPhone でページ内のまま再生する（無いと再生開始で全画面に切り替わる）。
                  playsInline
                  src={url}
                  // dvh だとアドレスバーの開閉で動画の高さが変わり、スクロール中にページがずれる。
                  // 縦持ちは、縦長の動画でも下の見出しとダウンロードが見える高さに抑える。
                  className="max-h-[80svh] w-full bg-black max-md:portrait:max-h-[60svh] md:rounded-md"
                  aria-label={`動画プレイヤー: ${state.video.title}`}
                  data-testid="video-player"
                >
                  お使いのブラウザは動画再生に対応していません。
                </video>
              )}
            </StatusView>
          </div>
          <div className="flex items-center gap-2">
            <Button
              className="max-md:flex-1"
              onClick={() => download.download(state.video)}
              disabled={download.isPreparing}
              aria-label={`ダウンロード: ${state.video.title}`}
              data-testid="playback-download-button"
            >
              {download.isPreparing ? "準備中..." : "ダウンロード"}
            </Button>
            <Button
              variant="outline"
              onClick={() => deletion.requestDelete(state.video)}
              aria-label={`${REMOVE_LABEL[state.video.uploadStatus]}: ${state.video.title}`}
              data-testid="playback-delete-button"
            >
              {REMOVE_LABEL[state.video.uploadStatus]}
            </Button>
          </div>
          {state.video.sharingAvailable && (
            <VideoSharePanel key={state.video.videoId} videoId={state.video.videoId} />
          )}
          <VideoDetail video={state.video} />
          {showComments ? (
            <CommentBackupPanel
              state={comments.state}
              isStarting={comments.isStarting}
              onStart={() => void comments.start()}
              onRetry={comments.refetch}
            />
          ) : null}
          {showComments && completedAt !== null ? (
            <YoutubeCommentList
              state={commentList.state}
              hasMore={commentList.hasMore}
              isLoadingMore={commentList.isLoadingMore}
              onLoadMore={commentList.loadMore}
              onRetry={commentList.refetch}
            />
          ) : null}
        </div>
      )}

      <DeleteConfirmDialog
        video={deletion.pendingVideo}
        isDeleting={deletion.isDeleting}
        onConfirm={deletion.confirmDelete}
        onCancel={deletion.cancelDelete}
      />
    </section>
  );
}
