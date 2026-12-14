import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, userEvent, within } from "storybook/test";
import { VideoPlaybackPage } from "@/app/VideoPlaybackPage";
import { makeRawVideo } from "@/test/factories";
import { withAppRoutes } from "@/test/storybook/decorators";
import {
  networkErrorHandler,
  pendingHandler,
  presignedErrorHandler,
  videoHandler,
  videoNotFoundHandler,
} from "@/test/storybook/msw";
import { issueShareHandler, revokeShareHandler } from "@/test/storybook/videoShare";

/**
 * 動画再生ページ（US-3 中核 / US-6 / US-11）。
 * `withAppRoutes` が実ルート定義（RequireAuth → AppShell → VideoPlaybackPage）を `/videos/v1` で描画する。
 * 署名 URL は Storybook 専用の `.invalid` ドメイン（`src/test/storybook/msw.ts`）で、`<video>` の
 * メディア要求も MSW が受け止めるため実ネットワークへは出ない（再生自体は行われない）。
 */
const meta = {
  title: "Pages/VideoPlaybackPage",
  component: VideoPlaybackPage,
  decorators: [withAppRoutes],
  parameters: {
    layout: "fullscreen",
    auth: "authenticated",
    router: { initialEntries: ["/videos/v1"] },
  },
} satisfies Meta<typeof VideoPlaybackPage>;

export default meta;
type Story = StoryObj<typeof meta>;

/** 既定ハンドラ: complete 動画 + 署名 URL 成功 → `<video>` + ダウンロード + 詳細。 */
export const Detail: Story = {};

export const Loading: Story = {
  parameters: {
    msw: { handlers: [pendingHandler("get", "/videos/:videoId")] },
  },
};

/** 詳細取得のネットワーク失敗（transport）→ error フォールバック + 再試行。 */
export const Error: Story = {
  parameters: {
    msw: { handlers: [networkErrorHandler("get", "/videos/:videoId")] },
  },
};

/** 未存在（404 video_not_found → notFound）。 */
export const NotFound: Story = {
  parameters: {
    msw: { handlers: [videoNotFoundHandler()] },
  },
};

/**
 * 空白のない長いタイトルと元 URL。スマホ幅で見出し・詳細が画面からはみ出さず折り返すことを確かめる。
 */
export const LongTitle: Story = {
  parameters: {
    msw: {
      handlers: [
        videoHandler(
          makeRawVideo({
            video_id: "v1",
            platform: "twitter",
            title: "https://twitter.com/example_user_name/status/1234567890123456789",
            video_url: "https://twitter.com/example_user_name/status/1234567890123456789",
          }),
        ),
      ],
    },
  },
};

/** `upload_status: init` → 再生・ダウンロード不可（A3）。詳細のみ表示。 */
export const NotPlayable: Story = {
  parameters: {
    msw: {
      handlers: [
        videoHandler(
          makeRawVideo({
            video_id: "v1",
            title: "処理中の動画",
            upload_status: "init",
            backupdate: "2026-07-20",
          }),
        ),
      ],
    },
  },
};

/** 詳細は成功、署名 URL 取得が失敗（真の partial 状態）→ プレイヤー領域が error + 再試行。 */
export const SourceError: Story = {
  parameters: {
    msw: { handlers: [presignedErrorHandler()] },
  },
};

const shareHandlers = [
  videoHandler(
    makeRawVideo({
      video_id: "v1",
      platform: "other",
      title: "サンプル動画",
      sharing_available: true,
      video_url: "https://video.example.invalid/demo",
    }),
  ),
  issueShareHandler,
  revokeShareHandler,
];

export const ShareOptions: Story = {
  name: "共有リンク：有効期間を選ぶ",
  parameters: { msw: { handlers: shareHandlers } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(await canvas.findByText("動画を共有"));
    const select = canvas.getByRole("combobox", { name: "有効期間" });
    await expect(select).toHaveValue("5m");
    await expect(
      within(select)
        .getAllByRole("option")
        .map((item) => item.textContent),
    ).toEqual(["5分", "1時間", "1日", "30日"]);
  },
};

export const ShareIssued: Story = {
  name: "共有リンク：発行済み",
  parameters: { msw: { handlers: shareHandlers } },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(await canvas.findByText("動画を共有"));
    await userEvent.selectOptions(canvas.getByRole("combobox", { name: "有効期間" }), "30d");
    await userEvent.click(canvas.getByRole("button", { name: "共有リンクを発行" }));
    await expect(await canvas.findByText("共有リンクを発行しました。")).toBeVisible();
    await expect(canvas.getByRole("button", { name: "コピー" })).toBeVisible();
  },
};
