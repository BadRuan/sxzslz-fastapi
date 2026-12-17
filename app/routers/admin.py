from fastapi import APIRouter, Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from app.auth import get_current_user
from app.database import get_session
from app.model import User
from app.schema import DashboardOut
from app.service import DashboardService

router = APIRouter()


@router.get("/dashboard", response_model=DashboardOut)
async def get_dashboard(
    current_user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)
):
    """后台数据看板（需登录）：KPI / 近 30 天发文 / 分类分布 / 最近操作，按调用者收敛可见范围"""
    return await DashboardService(session).get(current_user)
