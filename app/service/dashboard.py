"""后台数据看板聚合服务：一次算出概览页全部数据，口径与 /articles/stats 一致。"""

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List

from sqlmodel import func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.storage import disk_stats
from app.dao.article import ArticleCrud
from app.dao.operation_log import OperationLogCrud
from app.model import Article, User
from app.schema.dashboard import (
    ActivityOut,
    CategorySliceOut,
    DailyPointOut,
    DashboardKpiOut,
    DashboardOut,
)
from app.settings import base_dir
from app.service.article import ArticleService

DAILY_DAYS = 30
CATEGORY_TOP = 5
ACTIVITY_LIMIT = 8


class DashboardService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.articles = ArticleCrud(session)

    async def get(self, current_user: User) -> DashboardOut:
        scope_user_id = None if current_user.is_superuser else current_user.id
        return DashboardOut(
            kpi=await self._kpi(current_user, scope_user_id),
            daily=await self._daily(scope_user_id),
            categories=await self._categories(scope_user_id),
            activities=await self._activities(scope_user_id),
        )

    async def _kpi(
        self, current_user: User, scope_user_id: int | None
    ) -> DashboardKpiOut:
        total_stmt = select(func.count()).select_from(Article).where(
            Article.is_deleted == False  # noqa: E712
        )
        if scope_user_id is not None:
            total_stmt = total_stmt.where(Article.user_id == scope_user_id)
        article_total = int((await self.session.exec(total_stmt)).one())

        user_total = int(
            (await self.session.exec(select(func.count()).select_from(User))).one()
        )

        _, label, start_at, window_user_id = ArticleService._stats_window(current_user)
        month_new_count = await self.articles.count_created_between(
            start_at, datetime.now(), window_user_id
        )

        try:
            total, used, _free, percent, uploads = await disk_stats(Path(base_dir))
        except (OSError, ValueError):
            # 磁盘不可读时给 0 而不是让整个看板 500：KPI 卡显示 0%，接口仍可用
            total, used, percent, uploads = 0, 0, 0.0, 0
        return DashboardKpiOut(
            article_total=article_total,
            user_total=user_total,
            month_new_count=month_new_count,
            month_label=label,
            storage_used_bytes=used,
            storage_uploads_bytes=uploads or 0,
            storage_total_bytes=total,
            storage_usage_percent=percent,
        )

    async def _daily(self, scope_user_id: int | None) -> List[DailyPointOut]:
        today = date.today()
        start = today - timedelta(days=DAILY_DAYS - 1)
        counts = await self.articles.count_daily(start, today, scope_user_id)
        return [
            DailyPointOut(
                date=(start + timedelta(days=i)).isoformat(),
                count=counts.get(start + timedelta(days=i), 0),
            )
            for i in range(DAILY_DAYS)
        ]

    async def _categories(self, scope_user_id: int | None) -> List[CategorySliceOut]:
        rows = await self.articles.count_by_category(scope_user_id)
        head, tail = rows[:CATEGORY_TOP], rows[CATEGORY_TOP:]
        slices = [CategorySliceOut(name=name, count=count) for name, count in head]
        if tail:
            slices.append(CategorySliceOut(name="其他", count=sum(c for _, c in tail)))
        return slices

    async def _activities(self, scope_user_id: int | None) -> List[ActivityOut]:
        logs, _total = await OperationLogCrud(self.session).list_paginated(
            operator_id=scope_user_id, page=1, page_size=ACTIVITY_LIMIT
        )
        return [
            ActivityOut(
                operator_name=log.operator_name,
                action=log.action,
                object_type=log.object_type,
                object_name=log.object_name,
                result=log.result,
                client_ip=log.client_ip,
                created_at=log.created_at,
            )
            for log in logs
        ]
