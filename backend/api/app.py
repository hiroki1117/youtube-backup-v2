from fastapi import FastAPI

from api.factory import build_app
from api.routes import (
    backup_router,
    comment_router,
    search_router,
    video_router,
    youtube_router,
)
from api.share_routes import share_admin_router, share_public_router


def create_app() -> FastAPI:
    # Export/local aggregate only. Each Lambda mounts just its own router from entrypoints/.
    return build_app(
        video_router,
        backup_router,
        comment_router,
        youtube_router,
        search_router,
        share_admin_router,
        public_router=share_public_router,
    )


app = create_app()
