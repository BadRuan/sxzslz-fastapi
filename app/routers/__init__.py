from .admin import router as admin_router
from .auth import router as auth_router
from .base import router as baseinfo_router
from .category import router as category_router
from .image import router as image_router
from .document import router as document_router
from .article import router as article_router
from .user import router as user_router
from .operation_log import router as operation_log_router
from .point import router as point_router
from .station_record import router as station_record_router

__all__ = [
    'admin_router',
    'auth_router',
    'baseinfo_router',
    'category_router',
    'image_router',
    'document_router',
    'article_router',
    'user_router',
    'operation_log_router',
    'point_router',
    'station_record_router'
]