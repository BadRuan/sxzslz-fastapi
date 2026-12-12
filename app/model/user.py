import asyncio
from datetime import date
from typing import TYPE_CHECKING, List, Optional
from uuid import uuid4
from sqlmodel import SQLModel, Field, Relationship
from sqlalchemy.orm import foreign
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHash

if TYPE_CHECKING:
    from app.model.article import Article

ph = PasswordHasher(
    time_cost=3,       # 迭代次数
    memory_cost=65536, # 内存成本 (64 MB)
    parallelism=4      # 并行线程数
)

def generate_slug() -> str:
    return uuid4().hex[:12]


class User(SQLModel, table=True):
    __tablename__: str = "user"

    id: int = Field(primary_key=True, default=None)  # type: ignore[arg-type]
    slug: str = Field(unique=True, default_factory=generate_slug)
    username: str = Field(unique=True, nullable=False)
    nickname: str = Field(unique=True, nullable=False)
    password: str = Field(nullable=False)
    # 超级管理员：可改任意文章（含作者/发布时间）、管理全部图片/文档；默认 False，存量用迁移脚本置 ruanfumin
    is_superuser: bool = Field(default=False)
    # 停用账户：不能登录，已签发的 token 立即失效（鉴权层拦截）；迁移脚本对存量置 True
    is_active: bool = Field(default=True)
    # 最近一次登录日期（每日登录计分、连续登录里程碑用）与连续登录天数
    last_login_date: Optional[date] = Field(default=None, nullable=True)
    login_streak: int = Field(default=0)
    # 头像：业务关联 image.slug（无数据库外键）；未设置时 avatar_url=null，默认 SVG 由前端渲染。
    # 该列由启动时 create_all 自动创建（新库）；create_all 不改已有表结构。
    # 历史版本的库结构升级脚本已清理，需要时可从 git 历史取回。
    avatar_slug: Optional[str] = Field(default=None, nullable=True, max_length=50)

    @property
    def avatar_url(self) -> Optional[str]:
        """头像可访问 URL（与 image 模块约定一致，相对路径由前端拼 BASE）；未设置返回 None。"""
        if not self.avatar_slug:
            return None
        return f"/image/{self.avatar_slug}"

    articles: List['Article'] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={
            "primaryjoin": "User.id == foreign(Article.user_id)"
        }
    )

    @classmethod
    def create_user(
        cls,
        username: str,
        nickname: str,
        password: str,
        is_superuser: bool = False,
    ):
        hash = ph.hash(password)
        return cls(
            username=username,
            nickname=nickname,
            password=hash,
            is_superuser=is_superuser,
        )

    def check_password(self, plain_password: str) -> bool:
        try:
            ph.verify(self.password, plain_password)
            return True
        except (VerifyMismatchError, InvalidHash):
            return False

    def set_password(self, plain_password: str) -> None:
        self.password = ph.hash(plain_password)

    # ---------- async 包装：argon2 单次 ~70ms CPU，必须离开事件循环 ----------

    @classmethod
    async def acreate_user(
        cls,
        username: str,
        nickname: str,
        password: str,
        is_superuser: bool = False,
    ) -> "User":
        """create_user 的异步版：Argon2 哈希放线程池，不阻塞事件循环。"""
        hashed = await asyncio.to_thread(ph.hash, password)
        return cls(
            username=username,
            nickname=nickname,
            password=hashed,
            is_superuser=is_superuser,
        )

    async def acheck_password(self, plain_password: str) -> bool:
        """check_password 的异步版：Argon2 verify 放线程池。"""
        return await asyncio.to_thread(self.check_password, plain_password)

    async def aset_password(self, plain_password: str) -> None:
        """set_password 的异步版：Argon2 哈希放线程池。"""
        self.password = await asyncio.to_thread(ph.hash, plain_password)
