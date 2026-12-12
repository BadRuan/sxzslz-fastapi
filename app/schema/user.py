from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schema.category import CategoryTree


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    nickname: str
    is_superuser: bool = False
    is_active: bool = True
    # 头像可访问 URL（相对路径，前端拼 BASE）；无头像为 null（默认 SVG 由前端渲染）
    avatar_url: Optional[str] = Field(default=None, description="头像 URL，未设置头像为 null")


class AvatarUpdate(BaseModel):
    """PUT /users/me/avatar：绑定本人上传的图片为头像。"""

    avatar_slug: str = Field(
        min_length=1, max_length=50, description="本人上传图片的 slug（来自 POST /image/ 响应）"
    )


class AvatarOut(BaseModel):
    """头像设置 / 清除结果；avatar_url 为 null 表示已恢复默认 SVG。"""

    avatar_url: Optional[str] = Field(default=None, description="当前头像 URL（null = 默认 SVG）")


class UserCreate(BaseModel):
    """POST /users/：超管创建普通账户。密码缺省为 settings.DEFAULT_USER_PASSWORD（abc123）"""

    username: str = Field(min_length=1, max_length=64, description="登录名（唯一）")
    nickname: str = Field(min_length=1, max_length=64, description="展示名（唯一）")
    password: str | None = Field(
        default=None, min_length=6, max_length=128, description="密码，缺省 abc123"
    )


class UserStatusUpdate(BaseModel):
    """PATCH /users/{id}/status：超管停用 / 启用普通账户"""

    is_active: bool = Field(description="True 启用，False 停用")


class UserStatusOut(BaseModel):
    """停用 / 启用结果"""

    id: int
    is_active: bool


class PasswordResetOut(BaseModel):
    detail: str


class BaseInfoOut(BaseModel):
    """首页基础信息：分类树 + 用户列表。"""

    category: list[CategoryTree] = []
    user: list[UserOut] = []
