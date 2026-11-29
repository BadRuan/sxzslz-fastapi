"""积分路由（/points）。

读接口公开（用户主页积分、榜单），写接口仅超管（管理员调分）。
"""

from fastapi import APIRouter, Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from app.auth import get_current_user
from app.database import get_session
from app.model import User
from app.schema import PointSummaryOut
from app.service.point import PointService

router = APIRouter()


@router.get("/me", response_model=PointSummaryOut)
async def my_points(
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    """我的积分概览：总分、日/月分、等级、下一等级阈值、连续登录天数"""
    return await PointService(session).summary(current_user)
