import logging
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict

from api.dependencies import require_auth
from api.routes import Service, VideoId, errors
from api.share_settings import get_share_repository
from repositories.video_shares import DynamoVideoShares
from usecases.models import DomainError
from usecases.shares import VideoShares


class ShareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lifetime: Literal["5m", "1h", "1d", "30d"] = "5m"


class ShareLink(BaseModel):
    token: str
    share_id: str
    expires_at: datetime


ShareStore = Annotated[DynamoVideoShares | None, Depends(get_share_repository)]
ShareIssuer = Annotated[str, Depends(require_auth)]
ShareId = Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")]


def get_video_shares(service: Service, store: ShareStore) -> VideoShares:
    return VideoShares(service, store)


Shares = Annotated[VideoShares, Depends(get_video_shares)]
share_admin_router = APIRouter(tags=["video sharing"], responses=errors)
share_public_router = APIRouter(tags=["video sharing"])
logger = logging.getLogger(__name__)
SHARE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


@share_admin_router.post("/videos/{video_id}/shares", response_model=ShareLink, status_code=201)
def issue_share(
    video_id: VideoId, body: ShareRequest, response: Response, shares: Shares, issuer: ShareIssuer
):
    """Issue a bearer link token only for a completed backup."""
    token, share_id, expires_at = shares.issue(video_id, body.lifetime, issuer)
    response.headers["Cache-Control"] = "no-store"
    return ShareLink(
        token=token, share_id=share_id, expires_at=datetime.fromtimestamp(expires_at, UTC)
    )


@share_admin_router.delete("/videos/{video_id}/shares/{share_id}", status_code=204)
def revoke_share(video_id: VideoId, share_id: ShareId, shares: Shares, issuer: ShareIssuer):
    """Revoke a link issued by this account, without changing the backup."""
    shares.revoke(video_id, share_id, issuer)


def share_error(status: int, message: str) -> HTMLResponse:
    return HTMLResponse(
        '<!doctype html><html lang="ja"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>共有された動画</title><main><h1>共有された動画</h1><p>{message}</p></main></html>",
        status_code=status,
        headers=SHARE_HEADERS,
    )


@share_public_router.get(
    "/share/{token}",
    response_class=RedirectResponse,
    status_code=302,
    responses={
        302: {
            "description": "Short-lived S3 playback URL",
            "headers": {"Location": {"schema": {"type": "string", "format": "uri"}}},
        },
        404: {
            "description": "Invalid, expired, or unavailable share",
            "content": {"text/html": {}},
        },
        503: {"description": "Video sharing temporarily unavailable", "content": {"text/html": {}}},
    },
)
def redeem_share(token: str, shares: Shares):
    """Open a shared video with a plain GET, without an account session."""
    try:
        result = shares.playback(token)
        return RedirectResponse(result.url, status_code=302, headers=SHARE_HEADERS)
    except DomainError as error:
        if error.status == 404:
            return share_error(
                404, "リンクが無効か、期限が切れています。共有元に新しいリンクを依頼してください。"
            )
    except Exception as error:
        # Log only the error class; neither the bearer path nor exception text is safe.
        logger.warning("Shared playback failed: %s", type(error).__name__)
    return share_error(503, "動画を開けませんでした。時間をおいてもう一度お試しください。")
