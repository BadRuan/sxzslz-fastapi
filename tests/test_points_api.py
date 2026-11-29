"""积分系统：表结构 / 质量系数 / 等级 / 累计与去重 / 惰性重置"""
from datetime import date, timedelta
from typing import Optional

from sqlalchemy import inspect

from app.model import PointRecord, PointSummary, User


async def test_point_tables_created(engine):
    """需求：建表时产出 point_record / point_summary，user 增加停用与登录字段"""
    async with engine.connect() as conn:
        names = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
        user_cols = await conn.run_sync(
            lambda c: {col["name"] for col in inspect(c).get_columns("user")}
        )

    assert {"point_record", "point_summary"} <= names
    assert {"is_active", "last_login_date", "login_streak"} <= user_cols
