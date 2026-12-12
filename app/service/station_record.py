"""泵站运行记录服务层（设计 §3、§6）。

校验失败抛 ServiceError（→ 400）；权限 403/404 由路由层用 HTTPException 处理。
xlsx 导入导出（oracle.md §导入导出）：导出/模板 openpyxl 生成、导入逐行校验，
合法行批量入库、错误行返回 {row, reason}；DB 级异常整批回滚。
"""

import io
from datetime import date, datetime, timedelta
from typing import Optional, Sequence
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.datetime import from_excel
from openpyxl.utils.exceptions import InvalidFileException
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.error import ServiceError
from app.dao import StationRecordCrud
from app.model import StationRecord, User
from app.schema import (
    PageResponse,
    StationOverviewOut,
    StationRecordCreate,
    StationRecordImportError,
    StationRecordImportOut,
    StationRecordOut,
    StationRecordUpdate,
    page_response,
)
from app.service.operation_log import OperationService
from app.settings import settings
from app.types import (
    RUN_STATUSES,
    STATION_NAMES,
    STATION_RECORD_DEFAULT_PAGE_SIZE,
    STATION_RECORD_EXPORT_MAX_ROWS,
    STATION_RECORD_IMPORT_MAX_ROWS,
)

# 导入导出共用表头（与模板/导出一致，13 列，oracle.md 精确抄录）
EXPORT_HEADERS: tuple[str, ...] = (
    "泵站名称",
    "开始时间",
    "结束时间",
    "运行小时",
    "进水池水位(米)",
    "出水池水位(米)",
    "净扬程(米)",
    "电压(V)",
    "电流(A)",
    "机温(℃)",
    "水泵流量(m³/s)",
    "运行情况",
    "值班人员",
)
_REQUIRED_IMPORT_COLUMNS: tuple[str, ...] = (
    "泵站名称",
    "开始时间",
    "结束时间",
    "电压(V)",
    "电流(A)",
    "运行情况",
    "值班人员",
)
_OPTIONAL_IMPORT_COLUMNS: tuple[str, ...] = (
    "进水池水位(米)",
    "出水池水位(米)",
    "净扬程(米)",
    "机温(℃)",
    "水泵流量(m³/s)",
)
EXCEL_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXCEL_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
# 时间列字符串解析格式（宽容：中划线/斜杠、带秒/不带秒、纯日期）
_TIME_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d",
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


def parse_inclusive_range(
    start_date: Optional[str], end_date: Optional[str]
) -> tuple[datetime, datetime]:
    """start_date/end_date → 左闭右开 datetime 区间（F3：overview 与明细列表共用单处实现）。

    两者必须成对提供且 start_date <= end_date（end_date 含当日），否则 ServiceError（→400）。
    """
    start_d = parse_date_param(start_date, "start_date")
    end_d = parse_date_param(end_date, "end_date")
    if start_d is None or end_d is None:
        raise ServiceError("start_date 与 end_date 必须同时提供")
    if start_d > end_d:
        raise ServiceError("start_date 不能晚于 end_date")
    start = datetime.combine(start_d, datetime.min.time())
    return start, datetime.combine(end_d + timedelta(days=1), datetime.min.time())


def resolve_overview_range(
    year: Optional[int], start_date: Optional[str], end_date: Optional[str]
) -> tuple[datetime, datetime]:
    """汇总范围（左闭右开）：year 或 start/end 二选一；都不传 = 当前自然年（契约见 docs/frontend-api.md）。

    口径（已批准）：当年累计含进行中记录，按 started_at 归属，naive now。
    """
    has_range = start_date is not None or end_date is not None
    if year is not None and has_range:
        raise ServiceError("year 与 start_date/end_date 不能同时使用")
    if year is not None:
        start = datetime(year, 1, 1)
        return start, datetime(year + 1, 1, 1)
    if has_range:
        return parse_inclusive_range(start_date, end_date)
    now = datetime.now()
    return now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0), now + timedelta(seconds=1)


def _object_name(record: StationRecord) -> str:
    """操作日志 object_name：站名 + 开始时间。"""
    return f"{record.station_name} {record.started_at.strftime('%Y-%m-%d %H:%M:%S')}"


def _record_row(record: StationRecord) -> list[object]:
    """记录 → 导出行（与模板表头一一对应，时间为文本 YYYY-MM-DD HH:MM:SS）。"""
    return [
        record.station_name,
        record.started_at.strftime(EXCEL_TIME_FORMAT),
        record.ended_at.strftime(EXCEL_TIME_FORMAT),
        record.run_hours,
        record.inflow_level,
        record.outflow_level,
        record.net_head,
        record.voltage,
        record.current,
        record.machine_temp,
        record.flow_rate,
        record.run_status,
        record.operator,
    ]


def build_export_workbook(records: Sequence[StationRecord]) -> bytes:
    """导出工作簿：表头 + 数据行，返回 xlsx 字节（openpyxl 可重读）。"""
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "运行记录"
    worksheet.append(list(EXPORT_HEADERS))
    for record in records:
        worksheet.append(_record_row(record))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def build_template_workbook() -> bytes:
    """导入模板：表头 + 1 示例行（运行小时列标注“自动计算，无需填写”）。"""
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "运行记录"
    worksheet.append(list(EXPORT_HEADERS))
    worksheet.append(
        [
            STATION_NAMES[0],
            "2025-01-01 08:00:00",
            "2025-01-01 10:30:00",
            "自动计算，无需填写",
            None,
            None,
            None,
            380,
            50,
            None,
            None,
            "正常",
            "张三",
        ]
    )
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _parse_cell_datetime(value: object, label: str) -> datetime:
    """单元格 → datetime。支持 datetime/date/字符串（多格式）/Excel 序列号数字；
    失败抛 ServiceError（→ 行级错误）。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            parsed = from_excel(value)
        except Exception:
            raise ServiceError(f"{label}格式无效") from None
        if isinstance(parsed, datetime):
            return parsed
        raise ServiceError(f"{label}格式无效")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ServiceError(f"{label}不能为空")
        for fmt in _TIME_FORMATS:
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
        raise ServiceError(f"{label}格式无效")
    raise ServiceError(f"{label}格式无效")


def _parse_cell_float(value: object, label: str, *, required: bool) -> Optional[float]:
    """可选/必填数值列：空 → None（可选列）；非数字 → ServiceError（→ 行级错误）。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ServiceError(f"{label}不能为空")
        return None
    if isinstance(value, bool):
        raise ServiceError(f"{label}必须为数字")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            raise ServiceError(f"{label}必须为数字") from None
    raise ServiceError(f"{label}必须为数字")


def _parse_import_row(
    row: Sequence[object], header_index: dict[str, int], created_by: int
) -> StationRecord:
    """Excel 数据行 → StationRecord（校验失败抛 ServiceError；run_hours 服务端计算，
    忽略文件里的“运行小时”列；created_by=导入者）。"""

    def cell(name: str) -> object:
        index = header_index.get(name)
        if index is None or index >= len(row):
            return None
        return row[index]

    raw_station = cell("泵站名称")
    if not isinstance(raw_station, str) or not raw_station.strip():
        raise ServiceError("泵站名称不能为空")
    station_name = raw_station.strip()
    _validate_station_name(station_name)

    started_at = _parse_cell_datetime(cell("开始时间"), "开始时间")
    ended_at = _parse_cell_datetime(cell("结束时间"), "结束时间")
    _validate_times(started_at, ended_at)

    raw_status = cell("运行情况")
    if not isinstance(raw_status, str) or not raw_status.strip():
        raise ServiceError("运行情况不能为空")
    run_status = raw_status.strip()
    _validate_run_status(run_status)

    voltage = _parse_cell_float(cell("电压(V)"), "电压(V)", required=True)
    current = _parse_cell_float(cell("电流(A)"), "电流(A)", required=True)
    inflow_level = _parse_cell_float(cell("进水池水位(米)"), "进水池水位(米)", required=False)
    outflow_level = _parse_cell_float(cell("出水池水位(米)"), "出水池水位(米)", required=False)
    net_head = _parse_cell_float(cell("净扬程(米)"), "净扬程(米)", required=False)
    machine_temp = _parse_cell_float(cell("机温(℃)"), "机温(℃)", required=False)
    flow_rate = _parse_cell_float(cell("水泵流量(m³/s)"), "水泵流量(m³/s)", required=False)

    raw_operator = cell("值班人员")
    if not isinstance(raw_operator, str) or not raw_operator.strip():
        raise ServiceError("值班人员不能为空")
    operator = raw_operator.strip()

    return StationRecord(
        station_name=station_name,
        started_at=started_at,
        ended_at=ended_at,
        run_hours=compute_run_hours(started_at, ended_at),
        inflow_level=inflow_level,
        outflow_level=outflow_level,
        net_head=net_head,
        voltage=voltage,
        current=current,
        machine_temp=machine_temp,
        flow_rate=flow_rate,
        run_status=run_status,
        operator=operator,
        created_by=created_by,
    )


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
        started_from: Optional[datetime] = None
        started_before: Optional[datetime] = None
        if start_date is not None or end_date is not None:
            started_from, started_before = parse_inclusive_range(start_date, end_date)
        rows, total = await self.crud.list_paginated(
            station_name=station_name,
            run_status=run_status,
            created_by=created_by,
            started_from=started_from,
            started_before=started_before,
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
        """12 站固定顺序汇总；month=本月口径（恒定），
        year=所选范围累计（缺省当前自然年，含进行中，按 started_at 左闭右开）；total/count/latest 恒为全量。"""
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

    # ---------- 导入导出 ----------

    async def export(
        self,
        *,
        station_name: Optional[str] = None,
        run_status: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        created_by: Optional[int] = None,
        user: User,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> bytes:
        """按筛选导出 xlsx（与列表同条件集）；超过上限抛 ServiceError（→400）。

        可见范围由路由层经 created_by 收敛（超管 None=全量，普通=本人）。
        """
        started_from: Optional[datetime] = None
        started_before: Optional[datetime] = None
        if start_date is not None or end_date is not None:
            started_from, started_before = parse_inclusive_range(start_date, end_date)
        rows, total = await self.crud.list_all(
            station_name=station_name,
            run_status=run_status,
            created_by=created_by,
            started_from=started_from,
            started_before=started_before,
        )
        if total > STATION_RECORD_EXPORT_MAX_ROWS:
            raise ServiceError(
                f"导出数据超过 {STATION_RECORD_EXPORT_MAX_ROWS} 条上限，请缩小筛选范围后重试"
            )
        content = build_export_workbook(rows)
        await OperationService(self.session).log_operation(
            action="export",
            object_type=OBJECT_TYPE,
            object_id=str(total),
            object_name=f"导出运行记录 {total} 条",
            operator_id=user.id,
            operator_name=user.nickname,
            client_ip=client_ip,
            user_agent=user_agent,
        )
        return content

    def build_template(self) -> bytes:
        """导入模板 xlsx（表头 + 示例行）。"""
        return build_template_workbook()

    async def import_xlsx(
        self,
        *,
        content: bytes,
        filename: str,
        user: User,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> StationRecordImportOut:
        """逐行校验导入：合法行批量入库、错误行返回 {row, reason}；
        文件非法/表头缺列 → ServiceError（→400）；DB 级异常整批回滚。"""
        if not content:
            raise ServiceError("文件为空")
        if len(content) > settings.MAX_IMPORT_FILE_SIZE_MB * 1024 * 1024:
            raise ServiceError(
                f"文件大小超过 {settings.MAX_IMPORT_FILE_SIZE_MB}MB 上限"
            )
        try:
            workbook = load_workbook(
                io.BytesIO(content), read_only=True, data_only=True
            )
        except (BadZipFile, InvalidFileException):
            raise ServiceError("无效的 Excel 文件，请使用 .xlsx 格式模板") from None
        try:
            worksheet = workbook.active
            rows_iter = worksheet.iter_rows(values_only=True)
            try:
                header_row = next(rows_iter)
            except StopIteration:
                raise ServiceError("Excel 文件没有表头行") from None
            header_index = {
                str(header).strip() if header is not None else "": index
                for index, header in enumerate(header_row)
            }
            missing = [
                name for name in _REQUIRED_IMPORT_COLUMNS if name not in header_index
            ]
            if missing:
                raise ServiceError(f"表头缺少必填列：{'、'.join(missing)}")
            records: list[StationRecord] = []
            errors: list[StationRecordImportError] = []
            for row_no, row in enumerate(rows_iter, start=2):
                if row is None or all(
                    cell is None or (isinstance(cell, str) and not cell.strip())
                    for cell in row
                ):
                    continue
                if len(records) >= STATION_RECORD_IMPORT_MAX_ROWS:
                    raise ServiceError(
                        f"导入数据超过 {STATION_RECORD_IMPORT_MAX_ROWS} 条上限，请分批导入"
                    )
                try:
                    records.append(_parse_import_row(row, header_index, user.id))
                except ServiceError as exc:
                    errors.append(StationRecordImportError(row=row_no, reason=str(exc)))
        finally:
            workbook.close()

        imported = 0
        if records:
            try:
                await self.crud.add_many(records)
                imported = len(records)
            except Exception as exc:  # DB 级异常：整批回滚（会话随请求 rollback）
                await OperationService(self.session).log_operation(
                    action="import",
                    object_type=OBJECT_TYPE,
                    object_id="0",
                    object_name=filename or "运行记录导入",
                    result="failed",
                    message=f"导入失败（数据库错误）：{exc}",
                    operator_id=user.id,
                    operator_name=user.nickname,
                    client_ip=client_ip,
                    user_agent=user_agent,
                )
                raise ServiceError(
                    "导入失败（数据库错误），数据未写入，请检查文件后重试"
                ) from None
        await OperationService(self.session).log_operation(
            action="import",
            object_type=OBJECT_TYPE,
            object_id=str(imported),
            object_name=filename or "运行记录导入",
            message=f"导入 {imported} 条，失败 {len(errors)} 条",
            operator_id=user.id,
            operator_name=user.nickname,
            client_ip=client_ip,
            user_agent=user_agent,
        )
        return StationRecordImportOut(imported=imported, errors=errors)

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
