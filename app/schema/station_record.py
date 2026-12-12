"""泵站运行记录请求/响应模型（设计 §6）。

Create 不设 extra="forbid"：客户端若传 run_hours 等只读字段，Pydantic 默认
忽略未知字段，服务端 computed 值不会被覆盖。
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_serializer

# 与操作日志一致的展示格式（设计 §3.10）
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


class StationRecordCreate(BaseModel):
    """新增运行记录：六个必填字段 + 五个可选数值 + 运行情况（默认正常）。"""

    station_name: str = Field(max_length=50, description="泵站名称（12 站之一）")
    started_at: datetime = Field(description="运行开始时间")
    ended_at: datetime = Field(description="运行结束时间，必须晚于开始时间")
    voltage: float = Field(description="电压（V）")
    current: float = Field(description="电流（A）")
    operator: str = Field(max_length=50, description="值班人员")
    inflow_level: Optional[float] = Field(default=None, description="进水池水位（米）")
    outflow_level: Optional[float] = Field(default=None, description="出水池水位（米）")
    net_head: Optional[float] = Field(default=None, description="净扬程（米）")
    machine_temp: Optional[float] = Field(default=None, description="机温（℃）")
    flow_rate: Optional[float] = Field(default=None, description="水泵流量（m³/s）")
    run_status: str = Field(default="正常", max_length=10, description="正常/异常/停机")


class StationRecordUpdate(BaseModel):
    """部分更新：全部字段可选；显式 null 表示清空（必填字段置空 → 400）。"""

    station_name: Optional[str] = Field(default=None, max_length=50)
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    inflow_level: Optional[float] = None
    outflow_level: Optional[float] = None
    net_head: Optional[float] = None
    voltage: Optional[float] = None
    current: Optional[float] = None
    machine_temp: Optional[float] = None
    flow_rate: Optional[float] = None
    run_status: Optional[str] = Field(default=None, max_length=10)
    operator: Optional[str] = Field(default=None, max_length=50)


class StationRecordOut(BaseModel):
    """运行记录详情（公开明细与管理列表共用）。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    station_name: str
    started_at: datetime
    ended_at: datetime
    run_hours: float
    inflow_level: Optional[float] = None
    outflow_level: Optional[float] = None
    net_head: Optional[float] = None
    voltage: float
    current: float
    machine_temp: Optional[float] = None
    flow_rate: Optional[float] = None
    run_status: str
    operator: str
    created_by: int
    created_at: datetime

    @field_serializer("started_at", "ended_at", "created_at")
    def serialize_datetime(self, value: datetime) -> str:
        """时间列统一序列化为 YYYY-MM-DD HH:MM:SS。"""
        return value.strftime(TIME_FORMAT)


class StationOverviewOut(BaseModel):
    """12 站汇总行（GET /station-records/public/overview/）。"""

    station_name: str
    latest_record: Optional[StationRecordOut] = Field(
        default=None, description="该站 started_at 最新的一条，无记录为 null"
    )
    month_run_hours: float = Field(default=0.0, description="本月（1 日 00:00 起）累计运行小时；带 year/start_date/end_date 参数时为该范围口径")
    year_run_hours: float = Field(
        default=0.0, description="当年（1 月 1 日起，含进行中记录）累计运行小时；带范围参数时为该范围求和"
    )
    total_run_hours: float = Field(default=0.0, description="历史累计运行小时")
    record_count: int = Field(default=0, description="该站记录总数")


class StationRecordImportError(BaseModel):
    """导入失败行明细：Excel 行号（表头为第 1 行，数据从第 2 行起计）与原因。"""

    row: int
    reason: str


class StationRecordImportOut(BaseModel):
    """导入结果：合法行批量入库，失败行逐行报告（不中断整批）。"""

    imported: int = Field(default=0, description="成功导入条数")
    errors: list[StationRecordImportError] = Field(default=[], description="失败行明细")
