import { http, HttpResponse } from "msw";
import { TEST_API_BASE } from "@/test/handlers";

// 合成トークン。実際の署名ではなく、本番では一切利用できない。
export const STORY_SHARE_TOKEN = `demo-video.1800000000.${"a".repeat(64)}.${"b".repeat(64)}`;

const lifetimeMs: Record<string, number> = {
  "5m": 5 * 60_000,
  "1h": 60 * 60_000,
  "1d": 24 * 60 * 60_000,
  "30d": 30 * 24 * 60 * 60_000,
};

export const issueShareHandler = http.post(
  `${TEST_API_BASE}/videos/:videoId/shares`,
  async ({ request }) => {
    const body = (await request.json()) as { lifetime?: string } | null;
    const duration = lifetimeMs[body?.lifetime ?? "5m"];
    if (!Number.isFinite(duration)) {
      return HttpResponse.json({ detail: "invalid_share_lifetime" }, { status: 422 });
    }
    return HttpResponse.json(
      {
        token: STORY_SHARE_TOKEN,
        expires_at: new Date(Date.UTC(2026, 11, 14, 13, 45) + duration).toISOString(),
      },
      { status: 201 },
    );
  },
);

export const expiredShareHandler = http.post(`${TEST_API_BASE}/shared-playback`, () =>
  HttpResponse.json({ detail: "share_unavailable" }, { status: 404 }),
);
