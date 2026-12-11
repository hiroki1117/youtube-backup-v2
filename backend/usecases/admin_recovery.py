"""Recovery for the IAM-only retry Lambda, not part of the web API."""

import hashlib
import json
import re
from collections import Counter
from itertools import islice
from urllib.parse import urlparse

from usecases.backup import ACTIVE
from usecases.models import DomainError

LIMIT = 100
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
TOKEN = re.compile(r"[0-9a-f]{64}")


def parse_request(event):
    if event == {}:
        return "retry", None
    if not isinstance(event, dict):
        raise ValueError("Expected an event object")
    mode = event.get("mode")
    if mode == "plan":
        ids = event.get("video_ids")
        if event.keys() - {"mode", "video_ids"} or (
            "video_ids" in event
            and (
                not isinstance(ids, list)
                or not 1 <= len(ids) <= LIMIT
                or any(not isinstance(i, str) or not VIDEO_ID.fullmatch(i) for i in ids)
                or len(set(ids)) != len(ids)
            )
        ):
            raise ValueError("Expected 1 to 100 distinct video IDs, or omit video_ids")
        return mode, ids
    if (
        mode == "retry_all"
        and event.keys() == {"mode", "legacy_writers_paused"}
        and event["legacy_writers_paused"] is True
    ):
        return mode, None
    if (
        mode == "apply"
        and event.keys() == {"mode", "selected", "legacy_writers_paused"}
        and event["legacy_writers_paused"] is True
    ):
        selected = event["selected"]
        if (
            isinstance(selected, dict)
            and 1 <= len(selected) <= LIMIT
            and all(
                isinstance(i, str)
                and VIDEO_ID.fullmatch(i)
                and isinstance(t, str)
                and TOKEN.fullmatch(t)
                for i, t in selected.items()
            )
        ):
            return mode, selected
    raise ValueError("Expected {}, plan, or retry_all/apply with legacy_writers_paused=true")


def snapshot_token(video):
    # Not authorization: IAM is the boundary. This binds consent to the inspected attempt.
    snapshot = [
        video.get(field)
        for field in (
            "video_id",
            "video_url",
            "platform",
            "s3fullpath",
            "request_timestamp",
            "backupdate",
            "batch_job_id",
            "backup_attempt_id",
            "backup_state",
        )
    ]
    return hashlib.sha256(
        json.dumps(snapshot, separators=(",", ":"), default=str).encode()
    ).hexdigest()


class AdminRecovery:
    def __init__(self, videos, jobs, submit, bucket):
        self.videos = videos
        self.jobs = jobs
        self.submit = submit
        self.bucket = bucket

    def classify(self, video, active):
        if not video:
            return "not_found"
        if video["upload_status"] != "init":
            return "complete"
        if video.get("deletion_token"):
            return "deletion_needs_reconciliation"
        job_id = video.get("batch_job_id")
        job = None
        if job_id:
            job = self.jobs.get(job_id)
            if job:
                if job["status"] in ACTIVE:
                    return "active_job"
                if job["status"] not in ("FAILED", "SUCCEEDED"):
                    return "unknown_job_state"
        elif video.get("backup_attempt_id") or video.get("backup_state"):
            # A submission might still be in flight (or have been accepted without a response).
            return "submission_needs_reconciliation"

        if not video.get("video_url") or not video.get("platform"):
            return "record_needs_reconciliation"
        path = urlparse(video.get("s3fullpath", ""))
        if path.scheme != "s3" or path.netloc != self.bucket or not path.path.rsplit("/", 1)[-1]:
            return "record_needs_reconciliation"
        if self.videos.has_object(video):
            return "stored_needs_completion_review"
        if (
            job_id in active.job_ids
            or video["video_url"] in active.urls
            or video["video_id"] in active.filenames
            or f"ABCXYZ{video['video_id']}" in active.filenames
            or path.path.rsplit("/", 1)[-1] in active.filenames
        ):
            return "active_job"
        if job:
            return "awaiting_object" if job["status"] == "SUCCEEDED" else "use_normal_retry"
        return "ready"

    def plan(self, ids=None):
        if ids is None:
            candidates = list(islice(self.videos.iterate("init"), LIMIT + 1))
            ids = [v["video_id"] for v in candidates]
        active = self.jobs.active_downloads()
        items = []
        for video_id in ids[:LIMIT]:
            video = self.videos.get(video_id)
            state = self.classify(video, active)
            item = {"video_id": video_id, "state": state}
            if state == "ready":
                item["token"] = snapshot_token(video)
            items.append(item)
        return {"mode": "plan", "items": items, "limit_reached": len(ids) > LIMIT}

    def apply(self, selected):
        active = self.jobs.active_downloads()
        items = []
        for video_id, token in selected.items():
            video = self.videos.get(video_id)
            state = self.classify(video, active)
            if state == "ready":
                if snapshot_token(video) != token:
                    state = "plan_changed"
                else:
                    try:
                        self.submit(video)
                        state = "submitted"
                    except DomainError as error:
                        if error.status != 409:
                            raise
                        state = error.code
            items.append({"video_id": video_id, "state": state})
        return {"mode": "apply", "items": items}

    def retry_all(self, *, should_stop=lambda: False):
        """Make a single pass over the backlog without requiring preview tokens."""
        active = self.jobs.active_downloads()
        started = checked = 0
        reasons: Counter[str] = Counter()
        stopped = None
        for candidate in self.videos.iterate("init"):
            video_id = candidate["video_id"]
            if should_stop():
                stopped = {"reason": "lambda_time_budget", "video_id": video_id}
                break
            checked += 1
            video = self.videos.get(video_id)
            state = self.classify(video, active)
            if state not in {"ready", "use_normal_retry"}:
                reasons[state] += 1
                continue
            try:
                self.submit(video)
            except DomainError as error:
                if error.status == 503:
                    # SubmitJob may have succeeded. Never retry the ambiguous submission.
                    reasons[error.code] += 1
                    stopped = {"reason": error.code, "video_id": video_id}
                    break
                if error.status != 409:
                    raise
                reasons[error.code] += 1
            else:
                started += 1
                # Also suppress aliases/duplicates encountered later in this invocation.
                active.urls.add(video["video_url"])
                active.filenames.add(video_id)
        return {
            "mode": "retry_all",
            "all_checked": stopped is None,
            "checked": checked,
            "started": started,
            "skipped": sum(reasons.values()),
            "skip_reasons": dict(reasons),
            "stopped": stopped,
        }
