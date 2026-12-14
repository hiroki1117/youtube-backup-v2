import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, test } from "vitest";
import { VideoSharePanel } from "@/components/VideoSharePanel";
import { TEST_API_BASE } from "@/test/handlers";
import { server } from "@/test/server";

const TOKEN = "b".repeat(43);
const SHARE_ID = "c".repeat(64);
const EXPIRY = "2026-12-28T12:01:00Z";

test("発行側では5分が初期値で、選んだ30日のリンクをコピーできる", async () => {
  const user = userEvent.setup();
  const requests: unknown[] = [];
  server.use(
    http.post(`${TEST_API_BASE}/videos/abcdefghijk/shares`, async ({ request }) => {
      expect(request.headers.get("authorization")).toMatch(/^Bearer /);
      requests.push(await request.json());
      return HttpResponse.json(
        { token: TOKEN, share_id: SHARE_ID, expires_at: EXPIRY },
        { status: 201 },
      );
    }),
    http.delete(`${TEST_API_BASE}/videos/abcdefghijk/shares/${SHARE_ID}`, ({ request }) => {
      expect(request.headers.get("authorization")).toMatch(/^Bearer /);
      return new HttpResponse(null, { status: 204 });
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
  const expected = `${TEST_API_BASE}/share/${TOKEN}`;
  expect(link).toHaveValue(expected);
  expect(requests).toEqual([{ lifetime: "30d" }]);
  await user.click(screen.getByRole("button", { name: "コピー" }));
  expect(await navigator.clipboard.readText()).toBe(expected);
  await user.click(screen.getByRole("button", { name: "このリンクを無効にする" }));
  expect(await screen.findByText("共有リンクを無効にしました。")).toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: "共有リンク" })).not.toBeInTheDocument();
});
