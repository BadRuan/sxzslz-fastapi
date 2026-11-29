"""积分服务：质量系数、等级、计分（含幂等与日内上限）

设计取舍（已与产品确认的简化）：
- 日内上限用「先求和再判断」实现，并发下同一用户可能轻微超过上限（见 shortcut 注释）
- 质量系数 Q 按动作发生时的赞/阅读量即时快照，不做历史回算
"""
import math
from datetime import date, datetime, time
from typing import List, Literal, Optional, Tuple

from sqlmodel.ext.asyncio.session import AsyncSession

from app.dao.point import PointCrud, PointSummaryCrud
from app.model import PointRecord, PointSummary

# 等级阈值（累计积分下界, 名称）；最高档没有下一档
LEVELS: List[Tuple[int, str]] = [
    (0, "见习作者"),
    (100, "撰稿人"),
    (500, "活跃作者"),
    (2000, "优质作者"),
    (5000, "特约作者"),
    (10000, "社区元老"),
]


def quality_factor(like_count: int, view_count: int) -> float:
    """质量系数 Q = min(2, 1 + log10(1 + 2*赞 + 阅读/5) / 10)，保留 4 位小数"""
    raw = 1 + math.log10(1 + 2 * like_count + view_count / 5) / 10
    return round(min(2.0, raw), 4)


def level_of(total_points: int) -> Tuple[int, str, Optional[int]]:
    """按累计积分返回 (等级阈值, 名称, 下一档阈值)；已满级时下一档为 None"""
    level, name = LEVELS[0]
    for threshold, label in LEVELS:
        if total_points >= threshold:
            level, name = threshold, label
    next_points = next((t for t, _ in LEVELS if t > total_points), None)
    return level, name, next_points


class PointService:
    """积分计分与查询"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.record_crud = PointCrud(session)
        self.summary_crud = PointSummaryCrud(session)

    async def award(
        self,
        user_id: int,
        action: str,
        base_points: int,
        *,
        source: Literal["behavior", "milestone", "admin"] = "behavior",
        article_id: Optional[int] = None,
        dedup_key: Optional[str] = None,
        quality: float = 1.0,
        daily_cap: Optional[int] = None,
        daily_actions: Optional[List[str]] = None,
    ) -> Optional[PointRecord]:
        """计分：幂等键重复、日内上限用尽时返回 None（不写流水、不动汇总）。

        quality 为质量系数（里程碑与管理调分传 1.0），基础分为正时最少计 1 分。
        """
        if dedup_key is not None and await self.record_crud.exists_dedup(dedup_key):
            return None

        points = round(base_points * quality)
        if base_points > 0:
            points = max(1, points)

        if daily_cap is not None:
            # shortcut: 先 SUM 再判断，非原子；并发计分同一用户时可能轻微超过日上限。
            # 若要严格封顶，改成带条件的原子 UPDATE 或按用户加行锁。
            actions = daily_actions or [action]
            since = datetime.combine(date.today(), time.min)
            used = 0
            for item in actions:
                used += await self.record_crud.sum_since(user_id, item, since)
            remaining = daily_cap - used
            if remaining <= 0:
                return None
            points = min(points, remaining)

        record = PointRecord(
            user_id=user_id,
            action=action,
            source=source,
            base_points=base_points,
            quality=quality,
            points=points,
            article_id=article_id,
            dedup_key=dedup_key,
        )
        await self.record_crud.add(record)
        await self.summary_crud.apply_delta(user_id, points)
        return record

    async def summary_for(self, user_id: int) -> PointSummary:
        """取用户汇总（缺失时懒创建）"""
        return await self.summary_crud.ensure(user_id)
