"""泵站运行记录数据访问层（只 flush，不 commit）。"""

from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import case, func
from sqlmodel import desc, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.model import StationRecord


class StationRecordCrud:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, record: StationRecord) -> StationRecord:
        self.session.add(record)
        await self.session.flush()
        return record

    async def save(self, record: StationRecord) -> StationRecord:
        """已跟踪实例改动后 flush（update 分支复用）。"""
        self.session.add(record)
        await self.session.flush()
        return record

    async def delete(self, record: StationRecord) -> None:
        await self.session.delete(record)
        await self.session.flush()

    async def get(self, record_id: int) -> Optional[StationRecord]:
        return await self.session.get(StationRecord, record_id)

    async def add_many(self, records: Sequence[StationRecord]) -> Sequence[StationRecord]:
        """批量入库（导入用）：add_all + 一次 flush。"""
        self.session.add_all(records)
        await self.session.flush()
        return records

    async def list_all(
        self,
        *,
        station_name: Optional[str] = None,
        run_status: Optional[str] = None,
        created_by: Optional[int] = None,
        started_from: Optional[datetime] = None,
        started_before: Optional[datetime] = None,
    ) -> tuple[Sequence[StationRecord], int]:
        """全量列表（导出用）：与 list_paginated 同条件集，但按 started_at ASC, id ASC
        返回（时间正序便于填写/回溯），并附带总数。"""
        conditions = []
        if station_name is not None:
            conditions.append(StationRecord.station_name == station_name)
        if run_status is not None:
            conditions.append(StationRecord.run_status == run_status)
        if created_by is not None:
            conditions.append(StationRecord.created_by == created_by)
        if started_from is not None:
            conditions.append(StationRecord.started_at >= started_from)
        if started_before is not None:
            conditions.append(StationRecord.started_at < started_before)
        base = select(StationRecord).where(*conditions)
        total = (
            await self.session.exec(select(func.count()).select_from(base.subquery()))
        ).one()
        rows = (
            await self.session.exec(
                base.order_by(
                    StationRecord.started_at.asc(), StationRecord.id.asc()
                )
            )
        ).all()
        return rows, int(total)

    async def list_paginated(
        self,
        *,
        station_name: Optional[str] = None,
        run_status: Optional[str] = None,
        created_by: Optional[int] = None,
        started_from: Optional[datetime] = None,
        started_before: Optional[datetime] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[Sequence[StationRecord], int]:
        """按 started_at DESC, id DESC 分页；返回 (rows, total)。

        started_from/started_before 为 started_at 左闭右开范围。
        """
        conditions = []
        if station_name is not None:
            conditions.append(StationRecord.station_name == station_name)
        if run_status is not None:
            conditions.append(StationRecord.run_status == run_status)
        if created_by is not None:
            conditions.append(StationRecord.created_by == created_by)
        if started_from is not None:
            conditions.append(StationRecord.started_at >= started_from)
        if started_before is not None:
            conditions.append(StationRecord.started_at < started_before)
        base = select(StationRecord).where(*conditions)
        total = (
            await self.session.exec(select(func.count()).select_from(base.subquery()))
        ).one()
        rows = (
            await self.session.exec(
                base.order_by(
                    desc(StationRecord.started_at), desc(StationRecord.id)
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
        return rows, int(total)

    async def aggregate_by_station(
        self, month_start: datetime, range_start: datetime, range_end: datetime
    ) -> Sequence[tuple[str, float, float, float, int]]:
        """单次分组查询返回每站 (station_name, 历史累计小时, 本月小时, 范围小时, 记录数)。

        范围（左闭右开，按 started_at）用于 year_run_hours：不带参数时与本月同区间。
        """
        month_hours = func.coalesce(
            func.sum(
                case(
                    (StationRecord.started_at >= month_start, StationRecord.run_hours),
                    else_=0,
                )
            ),
            0,
        )
        range_hours = func.coalesce(
            func.sum(
                case(
                    (
                        (StationRecord.started_at >= range_start)
                        & (StationRecord.started_at < range_end),
                        StationRecord.run_hours,
                    ),
                    else_=0,
                )
            ),
            0,
        )
        total_hours = func.coalesce(func.sum(StationRecord.run_hours), 0)
        stmt = select(
            StationRecord.station_name,
            total_hours,
            month_hours,
            range_hours,
            func.count(StationRecord.id),
        ).group_by(StationRecord.station_name)
        return (await self.session.exec(stmt)).all()

    async def latest_per_station(self) -> dict[str, StationRecord]:
        """每站 started_at 最新一条（同刻取 id 最大），返回 {站名: 记录}。"""
        row_number = func.row_number().over(
            partition_by=StationRecord.station_name,
            order_by=(desc(StationRecord.started_at), desc(StationRecord.id)),
        )
        subquery = select(StationRecord.id, row_number.label("rn")).subquery()
        ids = (
            await self.session.exec(select(subquery.c.id).where(subquery.c.rn == 1))
        ).all()
        if not ids:
            return {}
        records = (
            await self.session.exec(select(StationRecord).where(StationRecord.id.in_(ids)))
        ).all()
        return {record.station_name: record for record in records}
