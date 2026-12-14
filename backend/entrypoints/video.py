from mangum import Mangum

from api.factory import build_app
from api.routes import video_router, youtube_router
from api.share_routes import share_admin_router, share_public_router

handler = Mangum(
    build_app(video_router, youtube_router, share_admin_router, public_router=share_public_router),
    lifespan="off",
)
