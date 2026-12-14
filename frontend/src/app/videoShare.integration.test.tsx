import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { expect, test } from "vitest";
import { routes } from "@/app/routes";
import { VideoSharePanel } from "@/components/VideoSharePanel";
import { TEST_API_BASE } from "@/test/handlers";
import { server } from "@/test/server";

const TOKEN = `abcdefghijk.1791763500.${"b".repeat(64)}.${"c".repeat(64)}`;
const EXPIRY = "2026-12-28T12:01:00Z";

test("発行側では5分が初期値で、選んだ30日のリンクをコピーできる", async () => {
  const user = userEvent.setup();
  const requests: unknown[] = [];
  server.use(
    http.post(`${TEST_API_BASE}/videos/abcdefghijk/shares`, async ({ request }) => {
      expect(request.headers.get("authorization")).toMatch(/^Bearer /);
      requests.push(await request.json());
      return HttpResponse.json({ token: TOKEN, expires_at: EXPIRY }, { status: 201 });
    }),
  );
  render(<VideoSharePanel videoId="abcdefghijk" />);
  await user.click(screen.getByText("動画を共有"));
  const expiry = screen.getByRole("combobox", { name: "有効期間" });
  expect(expiry).toHaveValue("5m");
  expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
    "5分",
    "1時間",
    "1日",
    "30日",
  ]);
  await user.selectOptions(expiry, "30d");
  await user.click(screen.getByRole("button", { name: "共有リンクを発行" }));
  const link = await screen.findByRole("textbox", { name: "共有リンク" });
  const expected = new URL(`/share#${TOKEN}`, window.location.origin).href;
  expect(link).toHaveValue(expected);
  expect(requests).toEqual([{ lifetime: "30d" }]);
  await user.click(screen.getByRole("button", { name: "コピー" }));
  expect(await navigator.clipboard.readText()).toBe(expected);
});

test("共有画面を直接開けて、ログインせずに動画だけを読み込める", async () => {
  const user = userEvent.setup();
  const url = "https://s3.example.test/private-video.mp4";
  const requests: unknown[] = [];
  server.use(
    http.post(`${TEST_API_BASE}/shared-playback`, async ({ request }) => {
      expect(request.headers.get("authorization")).toBeNull();
      expect(request.credentials).toBe("omit");
      expect(new URL(request.url).search).toBe("");
      requests.push(await request.json());
      return HttpResponse.json({ url, expires_in: 60 });
    }),
  );
  const router = createMemoryRouter(routes, { initialEntries: [`/share#${TOKEN}`] });
  render(<RouterProvider router={router} />);
  expect(screen.getByRole("heading", { name: "共有された動画" })).toBeInTheDocument();
  expect(requests).toEqual([]);
  await user.click(screen.getByRole("button", { name: "動画を開く" }));
  const player = await screen.findByLabelText("共有された動画のプレイヤー");
  expect(player).toHaveAttribute("src", url);
  expect(requests).toEqual([{ token: TOKEN }]);
});

test("無効・期限切れリンクではプレイヤーを出さない", async () => {
  const user = userEvent.setup();
  server.use(
    http.post(`${TEST_API_BASE}/shared-playback`, () =>
      HttpResponse.json({ detail: "share_unavailable" }, { status: 404 }),
    ),
  );
  const router = createMemoryRouter(routes, { initialEntries: [`/share#${TOKEN}`] });
  render(<RouterProvider router={router} />);
  await user.click(screen.getByRole("button", { name: "動画を開く" }));
  expect(await screen.findByRole("status")).toHaveTextContent("有効期限が切れています");
  expect(screen.queryByLabelText("共有された動画のプレイヤー")).toBeNull();
});
