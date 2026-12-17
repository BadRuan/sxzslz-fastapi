"""后台数据看板响应模型（GET /admin/dashboard）。"""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_serializer


class DashboardKpiOut(BaseModel):
    """4 个 KPI 卡取值。文章相关按角色收敛；用户与存储在 4 个卡片中为全站口径。"""

    article_total: int = Field(ge=0, description="文章总数（超管全站 / 普通用户本人）")
    user_total: int = Field(ge=0, description="注册用户总数（含停用）")
    month_new_count: int = Field(ge=0, description="口径见 month_label")
    month_label: str = Field(description="如「本月新增文章」/「我的近半月发布」")
    storage_used_bytes: int = Field(ge=0)
    storage_uploads_bytes: int = Field(ge=0, description="uploads 上传目录占用字节数")
    storage_total_bytes: int = Field(ge=0)
    storage_usage_percent: float = Field(ge=0, le=100)


class DailyPointOut(BaseModel):
    date: str = Field(description="YYYY-MM-DD")
    count: int = Field(ge=0)


class CategorySliceOut(BaseModel):
    name: str
    count: int = Field(ge=0)


class ActivityOut(BaseModel):
    """最近活动表一行。"""

    operator_name: Optional[str] = None
    action: str
    object_type: str
    object_name: Optional[str] = None
    result: str
    client_ip: Optional[str] = None
    created_at: datetime

    @field_serializer("created_at")
    def serialize_created_at(self, value: datetime) -> str:
        return value.strftime("%Y-%m-%d %H:%M:%S")


class DashboardOut(BaseModel):
    kpi: DashboardKpiOut
    daily: List[DailyPointOut] = Field(description="固定 30 项，日期升序，无数据补 0")
    categories: List[CategorySliceOut] = Field(description="最多 6 项（前 5 + 其他）")
    activities: List[ActivityOut] = Field(description="最多 8 条，时间倒序")
