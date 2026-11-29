"""积分模块响应/请求模型"""
from typing import Optional

from pydantic import BaseModel


class PointSummaryOut(BaseModel):
    """我的积分概览（/points/me）"""

    total_points: int
    day_points: int
    month_points: int
    level: int
    level_name: str
    next_level_points: Optional[int]
    login_streak: int
    today_points: int
