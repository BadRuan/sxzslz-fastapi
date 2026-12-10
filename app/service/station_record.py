"""泵站运行记录服务层（设计 §3、§6）。

校验失败抛 ServiceError（→ 400）；权限 403/404 由路由层用 HTTPException 处理。
"""

from datetime import date, datetime, timedelta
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


def parse_date_param(value: Optional[str], name: str) -> Optional[date]:
    """查询参数 YYYY-MM-DD 解析；非法 → ServiceError（→400）。"""
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ServiceError(f"无效的日期参数 {name}") from None


def parse_year_param(value: Optional[str]) -> Optional[int]:
    """year 查询参数解析；非法 → ServiceError（→400，与日期参数口径一致）。"""
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        raise ServiceError("无效的日期参数 year") from None


def resolve_overview_range(
    year: Optional[int], start_date: Optional[str], end_date: Optional[str]
) -> tuple[datetime, datetime]:
    """汇总范围（左闭右开）：year 或 start/end 二选一；都不传 = 本月。

    口径（已批准）：当年累计含进行中记录，按 started_at 归属，naive now。
    """
    has_range = start_date is not None or end_date is not None
    if year is not None and has_range:
        raise ServiceError("year 与 start_date/end_date 不能同时使用")
    if year is not None:
        start = datetime(year, 1, 1)
        return start, datetime(year + 1, 1, 1)
    if has_range:
        start_d = parse_date_param(start_date, "start_date")
        end_d = parse_date_param(end_date, "end_date")
        if start_d is None or end_d is None:
            raise ServiceError("start_date 与 end_date 必须同时提供")
        if start_d > end_d:
            raise ServiceError("start_date 不能晚于 end_date")
        start = datetime.combine(start_d, datetime.min.time())
        return start, datetime.combine(end_d + timedelta(days=1), datetime.min.time())
    now = datetime.now()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0), now + timedelta(seconds=1)


def _to_start_dt(value: Optional[date]) -> Optional[datetime]:
    """date → 当日 00:00（范围下界，闭）。"""
    return None if value is None else datetime.combine(value, datetime.min.time())


def _to_end_dt(value: Optional[date]) -> Optional[datetime]:
    """date → 次日 00:00（范围上界，开）。"""
    return None if value is None else datetime.combine(value + timedelta(days=1), datetime.min.time())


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
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        page: int = 1,
        page_size: int = STATION_RECORD_DEFAULT_PAGE_SIZE,
    ) -> PageResponse[StationRecordOut]:
        started_from = parse_date_param(start_date, "start_date")
        started_before_excl = _to_end_dt(parse_date_param(end_date, "end_date"))
        if (
            started_from is not None
            and started_before_excl is not None
            and datetime.combine(
                started_from + timedelta(days=1), datetime.min.time()
            )
            > started_before_excl
        ):
            # end_date 为含当日的上界（+1 天后为开区间界）；start>end 即空区间 → 400
            raise ServiceError("start_date 不能晚于 end_date")
        rows, total = await self.crud.list_paginated(
            station_name=station_name,
            run_status=run_status,
            created_by=created_by,
            started_from=_to_start_dt(started_from),
            started_before=started_before_excl,
            page=page,
            page_size=page_size,
        )
        return page_response(
            [StationRecordOut.model_validate(row) for row in rows],
            total,
            page,
            page_size,
        )

    async def overview(
        self,
        year: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> list[StationOverviewOut]:
        """12 站固定顺序汇总；month=本月口径（带范围参数时为该范围），
        year=当年累计（含进行中，按 started_at 左闭右开）；total/count/latest 恒为全量。"""
        now = datetime.now()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        range_start, range_end = resolve_overview_range(
            parse_year_param(year), start_date, end_date
        )
        aggregated = {
            name: (total, month, scoped, count)
            for name, total, month, scoped, count in await self.crud.aggregate_by_station(
                month_start, range_start, range_end
            )
        }
        latest = await self.crud.latest_per_station()
        result: list[StationOverviewOut] = []
        for name in STATION_NAMES:
            total, month, scoped, count = aggregated.get(name, (0, 0, 0, 0))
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
                    year_run_hours=round(float(scoped), 2),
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
