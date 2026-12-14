import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, userEvent, within } from "storybook/test";
import { SharedVideoPage } from "@/app/SharedVideoPage";
import { withAppRoutes } from "@/test/storybook/decorators";
import { expiredShareHandler, STORY_SHARE_TOKEN } from "@/test/storybook/videoShare";

const meta = {
  title: "Pages/SharedVideoPage",
  component: SharedVideoPage,
  decorators: [withAppRoutes],
  parameters: {
    layout: "fullscreen",
    auth: "unauthenticated",
    router: { initialEntries: [`/share#${STORY_SHARE_TOKEN}`] },
    msw: { handlers: [expiredShareHandler] },
  },
} satisfies Meta<typeof SharedVideoPage>;

export default meta;
type Story = StoryObj<typeof meta>;

/** リンクを受け取った側の最初の画面。ログイン画面を経由しない。 */
export const OpenLink: Story = {
  name: "受け取り側：動画を開く",
};

/** 期限切れは、開こうとした時点でサーバーが判定する。 */
export const ExpiredLink: Story = {
  name: "受け取り側：有効期限切れ",
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(await canvas.findByRole("button", { name: "動画を開く" }));
    await expect(await canvas.findByText(/有効期限が切れています/)).toBeVisible();
  },
};
