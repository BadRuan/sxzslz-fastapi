"""积分路由（/points）。

读接口公开（用户主页积分、榜单），写接口仅超管（管理员调分）。
"""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.auth import get_current_user, require_superuser
from app.database import get_session
from app.model import User
from app.routers._common import client_info
from app.schema import (
    PageResponse,
    PointAdjustRequest,
    PointRecordOut,
    PointRulesOut,
    PointSummaryOut,
    RankingOut,
    UserProfilePointsOut,
)
from app.service.point import PointService
from app.types import DEFAULT_PAGE, DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE

router = APIRouter()


@router.get("/rules", response_model=PointRulesOut)
async def point_rules(session: AsyncSession = Depends(get_session)):
    """公开积分规则：行为分值、里程碑、等级、质量系数"""
    return PointService(session).rules()


@router.get("/me", response_model=PointSummaryOut)
async def my_points(
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    """我的积分概览：总分、日/月分、等级、下一等级阈值、连续登录天数"""
    return await PointService(session).summary(current_user)


@router.get("/users/{user_id}", response_model=UserProfilePointsOut)
async def user_points(user_id: int, session: AsyncSession = Depends(get_session)):
    """公开查看某用户积分概览与等级"""
    profile = await PointService(session).profile_of(user_id)
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    return profile


@router.get("/records", response_model=PageResponse[PointRecordOut])
async def list_records(
    user_id: Optional[int] = Query(
        default=None, description="超管查看指定用户；普通用户忽略"
    ),
    page: int = Query(default=DEFAULT_PAGE, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(
        default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE, description="每页条数"
    ),
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    """积分流水：普通用户恒为本人，超管可看全站或按用户筛选"""
    if not current_user.is_superuser:
        user_id = current_user.id
    return await PointService(session).records(user_id, page, page_size)


@router.get("/ranking", response_model=RankingOut)
async def ranking(
    period: Literal["day", "month", "total"] = Query(
        default="total", description="统计周期：day 日榜 / month 月榜 / total 总榜"
    ),
    limit: int = Query(default=20, ge=1, le=100, description="榜单条数上限"),
    session: AsyncSession = Depends(get_session),
):
    """公开榜单"""
    return await PointService(session).ranking(period, limit)


@router.post("/adjust", response_model=PointRecordOut, status_code=status.HTTP_201_CREATED)
async def adjust_points(
    data: PointAdjustRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_superuser("仅超级管理员可调整积分")),
):
    """管理员手工调分（正数加分、负数扣分，扣分不会把总分扣成负数）"""
    client_ip, user_agent = client_info(request)
    record = await PointService(session).adjust(
        data.user_id,
        data.points,
        data.reason,
        operator_id=current_user.id,
        operator_name=current_user.nickname,
        client_ip=client_ip,
        user_agent=user_agent,
    )
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    return record
