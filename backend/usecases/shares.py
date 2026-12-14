"""Short-lived access to one immutable backup, without exposing the S3 key in the link."""

import hmac
import json
import math
import re
from hashlib import sha256

from usecases.models import DomainError, PlaybackUrl

SHARE_LIFETIMES = {"5m": 300, "1h": 3600, "1d": 86400, "30d": 2592000}
TOKEN = re.compile(r"([A-Za-z0-9_-]{1,128})\.([0-9]{1,12})\.([a-f0-9]{64})\.([a-f0-9]{64})")


def _backup_fingerprint(video: dict) -> str:
    identity = [video["s3fullpath"], video.get("request_timestamp"), video.get("backup_attempt_id")]
    return sha256(json.dumps(identity, default=str, separators=(",", ":")).encode()).hexdigest()


class VideoShares:
    def __init__(self, backup, key: str):
        self.backup = backup
        self.key = key.encode()

    def _signature(self, payload: str) -> str:
        return hmac.digest(self.key, b"video-share/v1:" + payload.encode(), "sha256").hex()

    def _require_key(self):
        if len(self.key) < 32:
            raise DomainError(503, "video_sharing_unavailable")

    def issue(self, video_id: str, lifetime: str) -> tuple[str, int]:
        self._require_key()
        video = self.backup.video(video_id)
        if video["upload_status"] != "complete":
            raise DomainError(409, "backup_not_complete")
        expires_at = math.floor(self.backup.clock()) + SHARE_LIFETIMES[lifetime]
        payload = f"{video_id}.{expires_at}.{_backup_fingerprint(video)}"
        return f"{payload}.{self._signature(payload)}", expires_at

    def playback(self, token: str) -> PlaybackUrl:
        self._require_key()
        match = TOKEN.fullmatch(token)
        invalid = DomainError(404, "share_unavailable")
        if match is None:
            raise invalid
        video_id, expires_at, fingerprint, signature = match.groups()
        payload = token.rsplit(".", 1)[0]
        if not hmac.compare_digest(signature, self._signature(payload)):
            raise invalid
        if int(expires_at) <= self.backup.clock():
            raise invalid
        # Look up the object only after authentication. A valid link cannot authorize a different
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
