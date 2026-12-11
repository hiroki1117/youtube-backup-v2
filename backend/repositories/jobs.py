import os
from dataclasses import dataclass, field
from functools import cached_property
from itertools import batched
from urllib.parse import urlparse

import boto3
from botocore.config import Config


@dataclass
class ActiveDownloads:
    job_ids: set[str] = field(default_factory=set)
    urls: set[str] = field(default_factory=set)
    filenames: set[str] = field(default_factory=set)


class JobRepository:
    """Batch registration/query and its SSM inputs. No AWS work until constructed/called."""

    def __init__(self, session=None):
        self.session = session or boto3.Session()

    @cached_property
    def batch(self):
        # SubmitJob has no idempotency token: never automatically resend an ambiguous request.
        return self.session.client("batch", config=Config(retries={"total_max_attempts": 1}))

    @cached_property
    def ssm(self):
        return self.session.client("ssm")

    def submit(self, video: dict, attempt_id: str) -> str:
        path = urlparse(video["s3fullpath"])
        values = self.ssm.get_parameters(
            Names=[
                os.environ["SSM_PROXY_PATH_PARAMETER"],
                os.environ["SSM_COOKIE_S3_PATH_PARAMETER"],
            ],
            WithDecryption=True,
        )
        params = {p["Name"]: p["Value"] for p in values["Parameters"]}
        env = {
            "URL": video["video_url"],
            "FILENAME": path.path.rsplit("/", 1)[-1],
            "S3PATH": f"s3://{path.netloc}{path.path.rsplit('/', 1)[0]}/",
            "PROXY_PATH": params.get(os.environ["SSM_PROXY_PATH_PARAMETER"], ""),
            "COOKIE_S3_PATH": params.get(os.environ["SSM_COOKIE_S3_PATH_PARAMETER"], ""),
        }
        result = self.batch.submit_job(
            jobName=f"youtube-backup-{attempt_id}",
            jobQueue=os.environ["JOB_QUEUE_NAME"],
            jobDefinition=(
                os.environ["YTDLP_JOB_DEFINITION_NAME"] + ":" + os.environ["YTDLP_JOB_REVISION"]
            ),
            containerOverrides={"environment": [{"name": k, "value": v} for k, v in env.items()]},
        )
        return result["jobId"]

    def terminate(self, job_id: str, reason: str) -> None:
        # Works in any non-terminal state: queued jobs are cancelled, running ones stopped.
        self.batch.terminate_job(jobId=job_id, reason=reason)

    def get(self, job_id: str) -> dict | None:
        jobs = self.batch.describe_jobs(jobs=[job_id])["jobs"]
        return jobs[0] if jobs else None

    def active_downloads(self) -> ActiveDownloads:
        # Both queues must be configured; missing permissions or incomplete evidence aborts.
        queues = {os.environ["JOB_QUEUE_NAME"], os.environ["RECOVERY_LEGACY_QUEUE"]}
        active_ids = set()
        states = ("SUBMITTED", "PENDING", "RUNNABLE", "STARTING", "RUNNING")
        for queue in sorted(queues):
            for status in states:
                for page in self.batch.get_paginator("list_jobs").paginate(
                    jobQueue=queue, jobStatus=status
                ):
                    active_ids.update(job["jobId"] for job in page["jobSummaryList"])
        active = ActiveDownloads()
        for ids in batched(sorted(active_ids), 100, strict=False):
            jobs = self.batch.describe_jobs(jobs=list(ids))["jobs"]
            if {job["jobId"] for job in jobs} != set(ids):
                raise RuntimeError("Active Batch inventory changed; run a new recovery plan")
            for job in jobs:
                if job["status"] in ("SUCCEEDED", "FAILED"):
                    continue
                env = {
                    entry["name"]: entry["value"]
                    for entry in job.get("container", {}).get("environment", [])
                }
                if not env.get("URL") or not env.get("FILENAME"):
                    raise RuntimeError("An active download could not be identified")
                active.job_ids.add(job["jobId"])
                active.urls.add(env["URL"])
                active.filenames.add(env["FILENAME"])
        return active
