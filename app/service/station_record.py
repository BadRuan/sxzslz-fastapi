"""泵站运行记录服务层（设计 §3、§6）。

校验失败抛 ServiceError（→ 400）；权限 403/404 由路由层用 HTTPException 处理。
"""

from datetime import datetime
from typing import Optional

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.error import ServiceError
from app.dao import StationRecordCrud
from app.model import StationRecord, User
from app.schema import (
    PageResponse,
    StationOverviewOut,
    StationRecordCreate,
    StationRecordOut,
    StationRecordUpdate,
    page_response,
)
from app.service.operation_log import OperationService
from app.types import (
    RUN_STATUSES,
    STATION_NAMES,
    STATION_RECORD_DEFAULT_PAGE_SIZE,
)

OBJECT_TYPE = "station_record"

# PATCH 显式传 null 即 400 的必填字段（设计 §6.2）
_REQUIRED_FIELDS = frozenset(
    {"station_name", "started_at", "ended_at", "voltage", "current", "operator"}
)


def compute_run_hours(started_at: datetime, ended_at: datetime) -> float:
    """运行小时 = 秒数差 / 3600，保留 2 位小数（设计 §3.3）。"""
    return round((ended_at - started_at).total_seconds() / 3600, 2)


def _validate_station_name(station_name: str) -> None:
    if station_name not in STATION_NAMES:
        raise ServiceError("无效的泵站名称")


def _validate_times(started_at: datetime, ended_at: datetime) -> None:
    if ended_at <= started_at:
        raise ServiceError("结束时间必须晚于开始时间")


def _validate_run_status(run_status: str) -> None:
    if run_status not in RUN_STATUSES:
        raise ServiceError("无效的运行情况")


def _object_name(record: StationRecord) -> str:
    """操作日志 object_name：站名 + 开始时间。"""
    return f"{record.station_name} {record.started_at.strftime('%Y-%m-%d %H:%M:%S')}"


class StationRecordService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.crud = StationRecordCrud(session)

    # ---------- 读 ----------

    async def get(self, record_id: int) -> Optional[StationRecord]:
        return await self.crud.get(record_id)

    async def list_paginated(
        self,
        *,
        station_name: Optional[str] = None,
        run_status: Optional[str] = None,
        created_by: Optional[int] = None,
        page: int = 1,
        page_size: int = STATION_RECORD_DEFAULT_PAGE_SIZE,
    ) -> PageResponse[StationRecordOut]:
        rows, total = await self.crud.list_paginated(
            station_name=station_name,
            run_status=run_status,
            created_by=created_by,
            page=page,
            page_size=page_size,
        )
        return page_response(
            [StationRecordOut.model_validate(row) for row in rows],
            total,
            page,
            page_size,
        )

    async def overview(self) -> list[StationOverviewOut]:
        """12 站固定顺序汇总；本月按 started_at 归属，历史累计含所有月份。"""
        month_start = datetime.now().replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )
        aggregated = {
            name: (total, month, count)
            for name, total, month, count in await self.crud.aggregate_by_station(
                month_start
            )
        }
        latest = await self.crud.latest_per_station()
        result: list[StationOverviewOut] = []
        for name in STATION_NAMES:
            total, month, count = aggregated.get(name, (0, 0, 0))
            latest_record = latest.get(name)
            result.append(
                StationOverviewOut(
                    station_name=name,
                    latest_record=(
                        StationRecordOut.model_validate(latest_record)
                        if latest_record is not None
                        else None
                    ),
                    month_run_hours=round(float(month), 2),
                    total_run_hours=round(float(total), 2),
                    record_count=int(count),
                )
            )
        return result

    # ---------- 写 ----------

    async def create(
        self,
        *,
        data: StationRecordCreate,
        user: User,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> StationRecordOut:
        _validate_station_name(data.station_name)
        _validate_times(data.started_at, data.ended_at)
        _validate_run_status(data.run_status)
        record = StationRecord(
            station_name=data.station_name,
            started_at=data.started_at,
            ended_at=data.ended_at,
            run_hours=compute_run_hours(data.started_at, data.ended_at),
            inflow_level=data.inflow_level,
            outflow_level=data.outflow_level,
            net_head=data.net_head,
            voltage=data.voltage,
            current=data.current,
            machine_temp=data.machine_temp,
            flow_rate=data.flow_rate,
            run_status=data.run_status,
            operator=data.operator,
            created_by=user.id,
        )
        await self.crud.add(record)
        await self._log("create_station_record", record, user, client_ip, user_agent)
        return StationRecordOut.model_validate(record)

    async def update(
        self,
        record: StationRecord,
        data: StationRecordUpdate,
        *,
        user: User,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> StationRecordOut:
        fields = data.model_dump(exclude_unset=True)

        for name in _REQUIRED_FIELDS:
            if name in fields and fields[name] is None:
                raise ServiceError("运行记录必填字段不能为空")
        if "station_name" in fields:
            _validate_station_name(fields["station_name"])
        if "run_status" in fields:
            if fields["run_status"] is None:
                raise ServiceError("无效的运行情况")
            _validate_run_status(fields["run_status"])

        started_at = fields.get("started_at", record.started_at)
        ended_at = fields.get("ended_at", record.ended_at)
        if "started_at" in fields or "ended_at" in fields:
            _validate_times(started_at, ended_at)
            record.run_hours = compute_run_hours(started_at, ended_at)

        for name, value in fields.items():
            setattr(record, name, value)
        await self.crud.save(record)
        await self._log("update_station_record", record, user, client_ip, user_agent)
        return StationRecordOut.model_validate(record)

    async def delete(
        self,
        record: StationRecord,
        *,
        user: User,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> None:
        await self.crud.delete(record)
        await self._log("delete_station_record", record, user, client_ip, user_agent)

    # ---------- 内部 ----------

    async def _log(
        self,
        action: str,
        record: StationRecord,
        user: User,
        client_ip: Optional[str],
        user_agent: Optional[str],
    ) -> None:
        """写操作留痕；OperationService 内部已保证失败不影响主业务。"""
        await OperationService(self.session).log_operation(
            action=action,
            object_type=OBJECT_TYPE,
            object_id=str(record.id),
            object_name=_object_name(record),
            operator_id=user.id,
            operator_name=user.nickname,
            client_ip=client_ip,
            user_agent=user_agent,
        )
