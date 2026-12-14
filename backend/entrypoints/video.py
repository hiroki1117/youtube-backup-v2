import logging

from mangum import Mangum

from api.factory import build_app
from api.routes import video_router, youtube_router
from api.share_routes import share_admin_router, share_public_router


class SharePathLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            return not any(isinstance(arg, str) and "/share/" in arg for arg in record.args)
        return True


logging.getLogger("mangum.http").addFilter(SharePathLogFilter())

handler = Mangum(
    build_app(video_router, youtube_router, share_admin_router, public_router=share_public_router),
    lifespan="off",
)
