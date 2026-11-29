"""积分系统：表结构 / 质量系数 / 等级 / 累计与去重 / 惰性重置"""
import math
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


async def test_quality_factor_bounds():
    """质量系数 Q = 1 + log10(1 + 2*赞 + 阅读/5)/10，夹在 [1, 2] 且保留 4 位"""
    from app.service.point import quality_factor

    assert quality_factor(0, 0) == 1.0
    assert quality_factor(0, 5) == round(1 + math.log10(1 + 2 * 0 + 5 / 5) / 10, 4)
    assert quality_factor(3, 20) > quality_factor(0, 5)
    assert quality_factor(10**11, 10**11) == 2.0


async def test_level_boundaries():
    """等级阈值：命中下界升级，最高等级没有下一档"""
    from app.service.point import level_of

    assert level_of(0) == (0, "见习作者", 100)
    assert level_of(99) == (0, "见习作者", 100)
    assert level_of(100) == (100, "撰稿人", 500)
    assert level_of(499) == (100, "撰稿人", 500)
    assert level_of(500)[1] == "活跃作者"
    assert level_of(2000)[1] == "优质作者"
    assert level_of(5000)[1] == "特约作者"
    assert level_of(10000) == (10000, "社区元老", None)
    assert level_of(99999) == (10000, "社区元老", None)


async def test_award_uses_dedup_and_cap(session, default_user):
    """同一 dedup_key 只计一次；日内上限按动作累计，用尽后不再加分"""
    from app.dao.point import PointSummaryCrud
    from app.service.point import PointService

    service = PointService(session)

    first = await service.award(
        default_user.id, "publish", 10, dedup_key="publish:1"
    )
    assert first is not None
    assert first.points == 10
    assert first.source == "behavior"

    again = await service.award(default_user.id, "publish", 10, dedup_key="publish:1")
    assert again is None

    summary = await PointSummaryCrud(session).get_by_user(default_user.id)
    assert summary is not None
    assert summary.total_points == 10

    for i in range(3):
        got = await service.award(
            default_user.id,
            "like_received",
            1,
            dedup_key=f"like:{i}",
            daily_cap=2,
        )
        if i < 2:
            assert got is not None
        else:
            assert got is None

    summary = await PointSummaryCrud(session).get_by_user(default_user.id)
    assert summary.total_points == 12


async def test_summary_lazy_reset(session, default_user):
    """日/月 key 过期后，下一次累加先把日/月分值清零"""
    from app.dao.point import PointSummaryCrud

    crud = PointSummaryCrud(session)
    summary = await crud.ensure(default_user.id)
    summary.day_key = "2000-01-01"
    summary.month_key = "2000-01"
    summary.day_points = 50
    summary.month_points = 50
    summary.total_points = 50
    session.add(summary)
    await session.flush()

    updated = await crud.apply_delta(default_user.id, 5)
    today = date.today()

    assert updated.total_points == 55
    assert updated.day_points == 5
    assert updated.month_points == 5
    assert updated.day_key == today.isoformat()
    assert updated.month_key == today.isoformat()[:7]
