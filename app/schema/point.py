"""积分模块响应/请求模型"""
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PointSummaryOut(BaseModel):
    """我的积分概览（/points/me）"""

    total_points: int
    day_points: int
    month_points: int
    level: int = Field(description="等级序号 1–6")
    level_name: str = Field(description="等级名称")
    level_points: int = Field(description="当前等级门槛积分")
    next_level_points: Optional[int]
    login_streak: int
    today_points: int


class UserProfilePointsOut(BaseModel):
    """他人积分概览（/points/users/{user_id}，公开）"""

    user_id: int
    nickname: str
    slug: str
    total_points: int
    level: int = Field(description="等级序号 1–6")
    level_name: str = Field(description="等级名称")
    level_points: int = Field(description="当前等级门槛积分")


class PointRecordOut(BaseModel):
    """积分流水（/points/records、调分返回）"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    action: str
    source: str
    base_points: int
    quality: float
    points: int
    article_id: Optional[int]
    operator_id: Optional[int]
    reason: Optional[str]
    dedup_key: Optional[str]
    create_at: datetime


class RuleBehaviorOut(BaseModel):
    """规则中的单项行为分"""

    action: str
    label: str
    points: int
    daily_cap: Optional[int]


class RuleMilestoneOut(BaseModel):
    """规则中的单条里程碑"""

    threshold: int
    points: int


class RuleMilestonesOut(BaseModel):
    """四类里程碑（阅读 / 获赞 / 发文 / 连续登录）"""

    view: List[RuleMilestoneOut]
    like: List[RuleMilestoneOut]
    publish: List[RuleMilestoneOut]
    streak: List[RuleMilestoneOut]


class RuleLevelOut(BaseModel):
    """规则中的等级档位"""

    threshold: int
    name: str


class RuleQualityOut(BaseModel):
    """质量系数说明"""

    formula: str
    max: float


class PointRulesOut(BaseModel):
    """积分规则（/points/rules，公开）"""

    behaviors: List[RuleBehaviorOut]
    milestones: RuleMilestonesOut
    levels: List[RuleLevelOut]
    quality: RuleQualityOut


class BackfillItemOut(BaseModel):
    """回填报告中单个用户的口径明细"""

    user_id: int
    nickname: str
    articles: int
    article_points: int
    images: int
    documents: int
    upload_points: int
    points: int
    skipped: bool


class BackfillReportOut(BaseModel):
    """历史积分回填报告（scripts/backfill_points.py）"""

    items: List[BackfillItemOut]
    created: int
    total_points: int


class RankingItemOut(BaseModel):
    """榜单条目"""

    rank: int
    user_id: int
    nickname: str
    slug: str
    points: int
    level: int = Field(description="等级序号 1–6")
    level_name: str = Field(description="等级名称")
    level_points: int = Field(description="当前等级门槛积分")


class RankingOut(BaseModel):
    """榜单（/points/ranking）"""

    period: Literal["day", "month", "total"]
    items: List[RankingItemOut]


class PointAdjustRequest(BaseModel):
    """管理员调分请求：points 不能为 0，reason 必填 1–200 字"""

    user_id: int = Field(description="被调分用户 ID")
    points: int = Field(description="调整分值，正数加分、负数扣分，不能为 0")
    reason: str = Field(min_length=1, max_length=200, description="调分原因")

    @field_validator("points")
    @classmethod
    def _points_not_zero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("调分分值不能为 0")
        return value
