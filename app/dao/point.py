"""积分 DAO：积分流水的写入/去重/累计，积分汇总的读取与惰性清零"""
from datetime import date, datetime
from typing import Dict, List, Literal, Optional, Tuple

from sqlmodel import desc, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.model import Article, Document, Image, PointRecord, PointSummary, User


class PointCrud:
    """积分流水读写（只 flush，事务由 get_session 统一提交）"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, record: PointRecord) -> PointRecord:
        """写入一条积分流水"""
        self.session.add(record)
        await self.session.flush()
        return record

    async def exists_dedup(self, dedup_key: str) -> bool:
        """幂等键是否已存在（同一动作只计一次）"""
        stmt = select(PointRecord.id).where(PointRecord.dedup_key == dedup_key)
        return (await self.session.exec(stmt)).first() is not None

    async def sum_since(self, user_id: int, action: str, since: datetime) -> int:
        """某用户某动作自 since 起的得分总和（日内上限用）"""
        stmt = select(func.coalesce(func.sum(PointRecord.points), 0)).where(
            PointRecord.user_id == user_id,
            PointRecord.action == action,
            PointRecord.create_at >= since,
        )
        return int((await self.session.exec(stmt)).one())

    async def count_published_by_user(self, user_id: int) -> int:
        """作者未删文章数（累计发文里程碑用）"""
        stmt = select(func.count()).where(
            Article.user_id == user_id, Article.is_deleted == False  # noqa: E712
        )
        return int((await self.session.exec(stmt)).one())

    async def list_live_article_counters(self) -> List[Tuple[int, int, int]]:
        """所有未删文章的 (作者 id, 阅读数, 点赞数)"""
        stmt = select(Article.user_id, Article.view_count, Article.like_count).where(
            Article.is_deleted == False  # noqa: E712
        )
        return [(int(u), int(v), int(l)) for u, v, l in (await self.session.exec(stmt)).all()]

    async def count_uploads_by_user(self, table: Literal["image", "document"]) -> Dict[int, int]:
        """按用户统计上传数量（image/document）"""
        model = Image if table == "image" else Document
        stmt = select(model.user_id, func.count()).group_by(model.user_id)
        return {int(u): int(c) for u, c in (await self.session.exec(stmt)).all()}

    async def list_records(
        self, user_id: Optional[int], page: int, page_size: int
    ) -> Tuple[List[PointRecord], int]:
        """按用户或全站分页查询积分流水，时间倒序（同刻按 id 倒序）"""
        base = select(PointRecord)
        if user_id is not None:
            base = base.where(PointRecord.user_id == user_id)
        count_stmt = select(func.count()).select_from(base.subquery())
        total = int((await self.session.exec(count_stmt)).one())

        offset = (page - 1) * page_size
        stmt = (
            base.order_by(desc(PointRecord.create_at), desc(PointRecord.id))  # type: ignore[arg-type]
            .offset(offset)
            .limit(page_size)
        )
        return list((await self.session.exec(stmt)).all()), total


class PointSummaryCrud:
    """积分汇总读写（每人一行，日/月分值按 key 惰性清零）"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_user(self, user_id: int) -> Optional[PointSummary]:
        """按用户取汇总行，不存在返回 None"""
        stmt = select(PointSummary).where(PointSummary.user_id == user_id)
        return (await self.session.exec(stmt)).first()

    async def ensure(self, user_id: int) -> PointSummary:
        """取汇总行，缺失时创建 0 分行（兼容存量用户）"""
        summary = await self.get_by_user(user_id)
        if summary is not None:
            return summary
        summary = PointSummary(user_id=user_id)
        self.session.add(summary)
        await self.session.flush()
        return summary

    async def apply_delta(self, user_id: int, delta: int) -> PointSummary:
        """累加积分：先按当前日/月清零过期分值，总分截断不低于 0。

        负数调分时按「实际生效的差值」回落到日/月分值，避免总分已截断到 0
        而日/月分值仍继续变负。
        """
        summary = await self.ensure(user_id)
        today = date.today()
        day_key = today.isoformat()
        month_key = day_key[:7]

        if summary.day_key != day_key:
            summary.day_key = day_key
            summary.day_points = 0
        if summary.month_key != month_key:
            summary.month_key = month_key
            summary.month_points = 0

        before = summary.total_points
        summary.total_points = max(0, before + delta)
        applied = summary.total_points - before
        summary.day_points = max(0, summary.day_points + applied)
        summary.month_points = max(0, summary.month_points + applied)
        summary.update_at = datetime.now()

        self.session.add(summary)
        await self.session.flush()
        return summary

    async def add_total_only(self, user_id: int, delta: int) -> PointSummary:
        """只累加累计总分，不触碰日/月分值与周期 key（历史回填用）"""
        summary = await self.ensure(user_id)
        summary.total_points += delta
        summary.update_at = datetime.now()
        self.session.add(summary)
        await self.session.flush()
        return summary

    async def list_ranking(
        self, period: Literal["day", "month", "total"], limit: int
    ) -> List[Tuple[PointSummary, User]]:
        """榜单：日榜/月榜只看当前周期内的分值，总榜看累计值。

        过期 key 的行不参与日榜/月榜（其日/月分值已被视为 0 之外的历史值）。
        """
        today = date.today()
        stmt = select(PointSummary, User).join(User, User.id == PointSummary.user_id)  # type: ignore[arg-type]
        if period == "day":
            stmt = stmt.where(PointSummary.day_key == today.isoformat()).order_by(
                desc(PointSummary.day_points), desc(PointSummary.total_points)  # type: ignore[arg-type]
            )
        elif period == "month":
            stmt = stmt.where(PointSummary.month_key == today.isoformat()[:7]).order_by(
                desc(PointSummary.month_points), desc(PointSummary.total_points)  # type: ignore[arg-type]
            )
        else:
            stmt = stmt.order_by(desc(PointSummary.total_points))  # type: ignore[arg-type]
        stmt = stmt.limit(limit)
        rows = (await self.session.exec(stmt)).all()
        return [(row[0], row[1]) for row in rows]
