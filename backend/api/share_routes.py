from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from api.routes import Service, VideoId, errors
from api.share_settings import video_share_signing_key
from usecases.models import ErrorResponse, PlaybackUrl
from usecases.shares import VideoShares


class ShareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lifetime: Literal["5m", "1h", "1d", "30d"] = "5m"


class ShareLink(BaseModel):
    token: str
    expires_at: datetime


class RedeemShare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: Annotated[str, Field(min_length=1, max_length=271, repr=False)]


def get_video_shares(service: Service) -> VideoShares:
    return VideoShares(service, video_share_signing_key())


Shares = Annotated[VideoShares, Depends(get_video_shares)]
share_admin_router = APIRouter(tags=["video sharing"], responses=errors)
share_public_router = APIRouter(
    tags=["video sharing"], responses={404: {"model": ErrorResponse}, 503: {"model": ErrorResponse}}
)


@share_admin_router.post("/videos/{video_id}/shares", response_model=ShareLink, status_code=201)
def issue_share(video_id: VideoId, body: ShareRequest, response: Response, shares: Shares):
    """Issue a bearer link token only for a completed backup."""
    token, expires_at = shares.issue(video_id, body.lifetime)
    response.headers["Cache-Control"] = "no-store"
    return ShareLink(token=token, expires_at=datetime.fromtimestamp(expires_at, UTC))


@share_public_router.post("/shared-playback", response_model=PlaybackUrl)
def redeem_share(body: RedeemShare, response: Response, shares: Shares):
    """Exchange a share token for playback of that single video. No account session is needed."""
    response.headers["Cache-Control"] = "no-store"
    return shares.playback(body.token)
