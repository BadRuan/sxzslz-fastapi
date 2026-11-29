"""积分系统模型：积分流水 point_record 与积分汇总 point_summary

表间仅业务层关联（无数据库外键）；流水靠 dedup_key 唯一约束保证同一动作只计一次。
"""
from datetime import date, datetime
from typing import Optional

from sqlmodel import Field, Index, SQLModel


class PointRecord(SQLModel, table=True):
    """积分流水：一次加/减分一行，作为汇总的唯一事实来源"""

    __tablename__: str = "point_record"

    id: int = Field(primary_key=True, default=None)  # type: ignore[arg-type]
    user_id: int = Field(nullable=False)
    # 行为：publish / like_received / view_received / file_upload / daily_login；里程碑：milestone_*；管理：admin_adjust
    action: str = Field(max_length=40)
    # 来源：behavior（行为分）/ milestone（里程碑）/ admin（管理员调分）
    source: str = Field(default="behavior", max_length=20)
    base_points: int = Field(default=0)
    # 质量系数 Q，里程碑与管理调分为 1
    quality: float = Field(default=1.0)
    points: int = Field(default=0)
    article_id: int = Field(default=None, nullable=True)
    operator_id: int = Field(default=None, nullable=True)
    reason: str = Field(default=None, max_length=200, nullable=True)
    # 幂等键：同一动作重复触发时靠唯一约束与预查去重
    dedup_key: str = Field(default=None, max_length=120, unique=True, nullable=True)
    create_at: datetime = Field(default_factory=datetime.now)

    __table_args__ = (
        Index("ix_point_record_user_create", "user_id", "create_at"),
        Index("ix_point_record_create", "create_at"),
        Index("ix_point_record_article", "article_id"),
        Index("ix_point_record_user_action_create", "user_id", "action", "create_at"),
    )


class PointSummary(SQLModel, table=True):
    """积分汇总：每人一行，日/月分值按 key 惰性清零"""

    __tablename__: str = "point_summary"

    id: int = Field(primary_key=True, default=None)  # type: ignore[arg-type]
    user_id: int = Field(unique=True, nullable=False)
    total_points: int = Field(default=0)
    day_points: int = Field(default=0)
    month_points: int = Field(default=0)
    day_key: str = Field(default_factory=lambda: date.today().isoformat(), max_length=10)
    month_key: str = Field(default_factory=lambda: date.today().isoformat()[:7], max_length=7)
    update_at: datetime = Field(default_factory=datetime.now)
