"""泵站运行记录模型（表 station_record）。

`created_by` 为业务层关联（无数据库级外键），与项目既有约定一致：表间关联
只用业务字段 + 应用层校验，不建 DB FOREIGN KEY。
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import Index
from sqlmodel import Field, SQLModel


class StationRecord(SQLModel, table=True):
    """泵站运行记录（设计 §5）。"""

    __tablename__ = "station_record"
    __table_args__ = (
        # 站内按开始时间查询/排序的主路径；同时覆盖仅按 station_name 的过滤
        Index("ix_station_record_station_started", "station_name", "started_at"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    station_name: str = Field(
        max_length=50, description="泵站名称，必须属于 app.types.STATION_NAMES"
    )
    started_at: datetime = Field(description="运行开始时间")
    ended_at: datetime = Field(description="运行结束时间，必须晚于 started_at")
    run_hours: float = Field(
        default=0.0, description="运行小时，后端计算并保留 2 位小数"
    )
    inflow_level: Optional[float] = Field(default=None, description="进水池水位（米）")
    outflow_level: Optional[float] = Field(default=None, description="出水池水位（米）")
    net_head: Optional[float] = Field(default=None, description="净扬程（米），手填")
    voltage: float = Field(description="电压（V）")
    current: float = Field(description="电流（A）")
    machine_temp: Optional[float] = Field(default=None, description="机温（℃）")
    flow_rate: Optional[float] = Field(default=None, description="水泵流量（m³/s）")
    run_status: str = Field(
        default="正常", max_length=10, index=True, description="运行情况：正常/异常/停机"
    )
    operator: str = Field(max_length=50, description="值班人员")
    created_by: int = Field(index=True, description="上传账号 user.id（业务层关联）")
    created_at: datetime = Field(
        default_factory=datetime.now, description="创建时间"
    )
