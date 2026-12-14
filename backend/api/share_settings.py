import os
from functools import lru_cache

from repositories.video_shares import DynamoVideoShares


def share_table_name() -> str:
    return os.environ.get("VIDEO_SHARE_TABLE_NAME", "").strip()


@lru_cache(maxsize=1)
def _share_repository(name: str) -> DynamoVideoShares:
    return DynamoVideoShares(name)


def get_share_repository() -> DynamoVideoShares | None:
    name = share_table_name()
    return _share_repository(name) if name else None
