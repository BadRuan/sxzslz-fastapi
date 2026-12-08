"""泵站运行记录路由（/station-records，设计 §6）。

公开读（匿名）：12 站汇总与明细分页；
管理（登录）：列表 / 新增 / 修改（本人或超管）/ 删除（仅超管）。
路由层不写业务逻辑，仅做权限与 404 拦截。
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.auth import get_current_user, require_superuser
from app.database import get_session
from app.model import User
from app.routers._common import client_info, ensure_owner_or_superuser, visible_user_id
from app.schema import (
    PageResponse,
    StationOverviewOut,
    StationRecordCreate,
    StationRecordOut,
    StationRecordUpdate,
)
from app.service import StationRecordService
from app.types import (
    DEFAULT_PAGE,
    STATION_RECORD_DEFAULT_PAGE_SIZE,
    STATION_RECORD_DELETE_FORBIDDEN,
    STATION_RECORD_FORBIDDEN,
    STATION_RECORD_MAX_PAGE_SIZE,
)

router = APIRouter()


@router.get(
    "/public/overview/",
    response_model=List[StationOverviewOut],
    summary="12 站运行汇总（公开）",
)
async def public_overview(session: AsyncSession = Depends(get_session)):
    """匿名可读；固定 12 条，顺序与设计 §4 常量一致"""
    return await StationRecordService(session).overview()


@router.get(
    "/public/",
    response_model=PageResponse[StationRecordOut],
    summary="运行记录明细分页（公开）",
)
async def public_list(
    station_name: Optional[str] = Query(default=None, description="按泵站名过滤"),
    run_status: Optional[str] = Query(default=None, description="按运行情况过滤"),
    page: int = Query(default=DEFAULT_PAGE, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(
        default=STATION_RECORD_DEFAULT_PAGE_SIZE,
        ge=1,
        le=STATION_RECORD_MAX_PAGE_SIZE,
        description=f"每页条数，上限 {STATION_RECORD_MAX_PAGE_SIZE}",
    ),
    session: AsyncSession = Depends(get_session),
):
    """匿名可读全部账号上传的记录，不做登录态收敛"""
    return await StationRecordService(session).list_paginated(
        station_name=station_name,
        run_status=run_status,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/", response_model=PageResponse[StationRecordOut], summary="运行记录分页（管理）"
)
async def admin_list(
    station_name: Optional[str] = Query(default=None, description="按泵站名过滤"),
    run_status: Optional[str] = Query(default=None, description="按运行情况过滤"),
    page: int = Query(default=DEFAULT_PAGE, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(
        default=STATION_RECORD_DEFAULT_PAGE_SIZE,
        ge=1,
        le=STATION_RECORD_MAX_PAGE_SIZE,
        description=f"每页条数，上限 {STATION_RECORD_MAX_PAGE_SIZE}",
    ),
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    """超管可看全部；普通账号强制只看本人记录"""
    return await StationRecordService(session).list_paginated(
        station_name=station_name,
        run_status=run_status,
        created_by=visible_user_id(current_user),
        page=page,
        page_size=page_size,
    )


@router.post(
    "/",
    response_model=StationRecordOut,
    status_code=status.HTTP_201_CREATED,
    summary="新增运行记录",
)
async def create_record(
    data: StationRecordCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    """created_by 取当前登录用户；run_hours 由后端计算，客户端传值被忽略"""
    client_ip, user_agent = client_info(request)
    return await StationRecordService(session).create(
        data=data,
        user=current_user,
        client_ip=client_ip,
        user_agent=user_agent,
    )


@router.patch(
    "/{record_id}",
    response_model=StationRecordOut,
    summary="修改运行记录（本人或超管）",
)
async def update_record(
    record_id: int,
    data: StationRecordUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    record = await StationRecordService(session).get(record_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="运行记录不存在")
    ensure_owner_or_superuser(
        record.created_by, current_user, forbidden_detail=STATION_RECORD_FORBIDDEN
    )
    client_ip, user_agent = client_info(request)
    return await StationRecordService(session).update(
        record,
        data,
        user=current_user,
        client_ip=client_ip,
        user_agent=user_agent,
    )


@router.delete(
    "/{record_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除运行记录（仅超管）",
)
async def delete_record(
    record_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_superuser(STATION_RECORD_DELETE_FORBIDDEN)),
):
    record = await StationRecordService(session).get(record_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="运行记录不存在")
    client_ip, user_agent = client_info(request)
    await StationRecordService(session).delete(
        record,
        user=current_user,
        client_ip=client_ip,
        user_agent=user_agent,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
