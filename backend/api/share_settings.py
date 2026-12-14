import os
import time
from functools import cache, lru_cache

import boto3
from botocore.exceptions import BotoCoreError, ClientError

_KEY_CACHE_SECONDS = 60


@cache
def _ssm():
    return boto3.client("ssm")


@lru_cache(maxsize=1)
def _secure_key(parameter: str, cache_window: int) -> str:
    # Cache successes and short outages alike. Never keep serving a stale key after failure.
    try:
        value = _ssm().get_parameter(Name=parameter, WithDecryption=True)["Parameter"]
    except BotoCoreError, ClientError:
        return ""
    return value["Value"] if value["Type"] == "SecureString" else ""


def video_share_signing_key() -> str:
    parameter = os.environ.get("VIDEO_SHARE_SIGNING_KEY_PARAMETER")
    if parameter:
        return _secure_key(parameter, int(time.monotonic()) // _KEY_CACHE_SECONDS)
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return ""
    return os.environ.get("VIDEO_SHARE_SIGNING_KEY", "")  # Local development and tests only.
