from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.auth import get_current_user
from app.core.storage import disk_stats
from app.database import get_session
from app.model import User
from app.schema import BaseInfoOut, StorageOut
from app.service import CategoryService, UserService
from app.settings import base_dir

router = APIRouter()


@router.get("/base/", response_model=BaseInfoOut)
async def get_base_info(session: AsyncSession = Depends(get_session)):
    categories = await CategoryService(session).get_tree()
    users = await UserService(session).get_all()
    return BaseInfoOut(category=categories, user=users)


@router.get("/base/storage", response_model=StorageOut)
async def get_storage(_: User = Depends(get_current_user)):
    """站点容量（需登录）：上传目录所在磁盘的总量/已用/剩余，并附带上传目录占用"""
    try:
        total, used, free, percent, uploads_bytes = await disk_stats(Path(base_dir))
    except (OSError, ValueError) as exc:  # 磁盘不可读：明确报错，不返回假数据
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="无法读取磁盘容量信息",
        ) from exc
    return StorageOut(
        total=total, used=used, free=free, usage_percent=percent, uploads_bytes=uploads_bytes
    )
