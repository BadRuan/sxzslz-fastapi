from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.auth import get_current_user, require_superuser
from app.dao import ImageCrud
from app.database import get_session
from app.model import User
from app.routers._common import client_info
from app.schema import (
    AvatarOut,
    AvatarUpdate,
    PasswordResetOut,
    UserCreate,
    UserOut,
    UserStatusOut,
    UserStatusUpdate,
)
from app.service import UserService
from app.types import ACCOUNT_MANAGE_FORBIDDEN, AVATAR_FORBIDDEN

router = APIRouter()


@router.post("/", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_account(
    data: UserCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_superuser(ACCOUNT_MANAGE_FORBIDDEN)),
):
    """创建普通账户（仅超管）；密码缺省为 settings.DEFAULT_USER_PASSWORD（abc123）"""
    client_ip, user_agent = client_info(request)
    return await UserService(session).create(
        data,
        operator_id=current_user.id,
        operator_name=current_user.nickname,
        client_ip=client_ip,
        user_agent=user_agent,
    )


@router.post("/{user_id}/reset-password", response_model=PasswordResetOut)
async def reset_account_password(
    user_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_superuser(ACCOUNT_MANAGE_FORBIDDEN)),
):
    """把普通账户密码重置为默认密码（仅超管）；超级管理员账户受保护"""
    client_ip, user_agent = client_info(request)
    service = UserService(session)
    target = await service.get_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    if target.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="不能重置超级管理员密码"
        )
    return await service.reset_password(
        target,
        operator_id=current_user.id,
        operator_name=current_user.nickname,
        client_ip=client_ip,
        user_agent=user_agent,
    )


@router.patch("/{user_id}/status", response_model=UserStatusOut)
async def update_account_status(
    user_id: int,
    data: UserStatusUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_superuser(ACCOUNT_MANAGE_FORBIDDEN)),
):
    """停用 / 启用普通账户（仅超管）：停用后无法登录，旧 token 立即失效"""
    client_ip, user_agent = client_info(request)
    service = UserService(session)
    target = await service.get_by_id(user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    if target.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="不能停用超级管理员账户"
        )
    return await service.set_active(
        target,
        data.is_active,
        operator_id=current_user.id,
        operator_name=current_user.nickname,
        client_ip=client_ip,
        user_agent=user_agent,
    )


@router.put("/me/avatar", response_model=AvatarOut)
async def update_my_avatar(
    data: AvatarUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    """设置本人头像：绑定本人上传的图片 slug（来自 POST /image/ 响应）。
    图片不存在 → 404；图片不是本人上传 → 403；非图片类型 → 400。"""
    client_ip, user_agent = client_info(request)
    image = await ImageCrud(session).get_by_slug(data.avatar_slug)
    if image is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="图片不存在"
        )
    if image.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=AVATAR_FORBIDDEN
        )
    return await UserService(session).set_avatar(
        current_user,
        image,
        client_ip=client_ip,
        user_agent=user_agent,
    )


@router.delete("/me/avatar", response_model=AvatarOut)
async def clear_my_avatar(
    request: Request,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(get_current_user),
):
    """清除本人头像（幂等）：avatar_url 恢复 null，前端渲染默认 SVG。"""
    client_ip, user_agent = client_info(request)
    return await UserService(session).clear_avatar(
        current_user,
        client_ip=client_ip,
        user_agent=user_agent,
    )
