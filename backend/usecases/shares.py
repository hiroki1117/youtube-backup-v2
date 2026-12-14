"""Short-lived access to one immutable backup, without exposing the S3 key in the link."""

import json
import math
import re
import secrets
from hashlib import sha256

from usecases.models import DomainError, PlaybackUrl

SHARE_LIFETIMES = {"5m": 300, "1h": 3600, "1d": 86400, "30d": 2592000}
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def _backup_fingerprint(video: dict) -> str:
    identity = [video["s3fullpath"], video.get("request_timestamp"), video.get("backup_attempt_id")]
    return sha256(json.dumps(identity, default=str, separators=(",", ":")).encode()).hexdigest()


class VideoShares:
    def __init__(self, backup, store):
        self.backup = backup
        self.store = store

    def _require_store(self):
        if self.store is None:
            raise DomainError(503, "video_sharing_unavailable")
        return self.store

    def issue(self, video_id: str, lifetime: str, issuer: str) -> tuple[str, str, int]:
        store = self._require_store()
        video = self.backup.video(video_id)
        if video["upload_status"] != "complete":
            raise DomainError(409, "backup_not_complete")
        now = math.floor(self.backup.clock())
        expires_at = now + SHARE_LIFETIMES[lifetime]
        for _ in range(3):
            token = secrets.token_urlsafe(32)
            share_id = sha256(token.encode("ascii")).hexdigest()
            if store.create(
                {
                    "share_id": share_id,
                    "video_id": video_id,
                    "issuer": issuer,
                    "issued_at": now,
                    "expires_at": expires_at,
                    "backup_fingerprint": _backup_fingerprint(video),
                }
            ):
                return token, share_id, expires_at
        raise DomainError(503, "video_sharing_unavailable")

    def revoke(self, video_id: str, share_id: str, issuer: str) -> None:
        if not self._require_store().revoke(
            share_id, video_id, issuer, math.floor(self.backup.clock())
        ):
            raise DomainError(404, "share_unavailable")

    def playback(self, token: str) -> PlaybackUrl:
        store = self._require_store()
        invalid = DomainError(404, "share_unavailable")
        if TOKEN.fullmatch(token) is None:
            raise invalid
        item = store.get(sha256(token.encode("ascii")).hexdigest())
        if item is None or "revoked_at" in item or item["expires_at"] <= self.backup.clock():
            raise invalid
        video_id, expires_at = item["video_id"], item["expires_at"]
        fingerprint = item["backup_fingerprint"]
        # Look up the object only after authorizing the share. A link cannot authorize a different
        # backup attempt, even after the original record has been deleted and recreated.
        try:
            video = self.backup.video(video_id)
        except DomainError as error:
            if error.status in (404, 409):
                raise invalid from None
            raise
        if video["upload_status"] != "complete" or fingerprint != _backup_fingerprint(video):
            raise invalid
        expires_in = min(3600, math.floor(int(expires_at) - self.backup.clock()))
        if expires_in <= 0:
            raise invalid
        url = self.backup.videos.playback_url(video, expires_in=expires_in, shared=True)
        # Credentials may take time to resolve. Do not hand out a URL if signing took long
        # enough that its relative TTL may extend beyond the share's absolute deadline.
        if math.floor(self.backup.clock()) + expires_in > int(expires_at):
            raise invalid
        return PlaybackUrl(url=url, expires_in=expires_in)
