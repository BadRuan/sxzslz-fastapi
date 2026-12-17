"""看板聚合逻辑：补零、前 5 + 其他、角色收敛、空库不崩。"""

import re
from datetime import datetime, timedelta

from app.dao.operation_log import OperationLogCrud
from app.model import Article, ArticleCategory, Category
from app.service import DashboardService


async def _article(session, *, user_id, title, create_at, category_id=None, is_deleted=False):
    a = Article(title=title, slug=f"s-{title}", content="x", user_id=user_id,
                create_at=create_at, is_deleted=is_deleted)
    session.add(a)
    await session.flush()
    if category_id:
        session.add(ArticleCategory(article_id=a.id, category_id=category_id))
        await session.flush()
    return a


async def test_daily_has_exactly_30_points_ascending(session, default_user):
    out = await DashboardService(session).get(default_user)
    assert len(out.daily) == 30
    dates = [p.date for p in out.daily]
    assert dates == sorted(dates)
    assert all(p.count == 0 for p in out.daily)  # 空库全 0


async def test_empty_db_returns_empty_lists(session, default_user):
    """新库：分类与活动为空数组，KPI 为用户数 1，不抛异常"""
    out = await DashboardService(session).get(default_user)
    assert out.categories == []
    assert out.activities == []
    assert out.kpi.user_total == 1
    assert out.kpi.article_total == 0


async def test_normal_user_sees_only_own_articles(session, default_user, superadmin):
    now = datetime.now()
    parent = Category(name="施工", parent_id=0, sort=1)
    session.add(parent)
    await session.flush()
    child = Category(name="土建", parent_id=parent.id, sort=1)
    session.add(child)
    await session.flush()
    await _article(session, user_id=default_user.id, title="mine", create_at=now, category_id=child.id)
    await _article(session, user_id=superadmin.id, title="theirs", create_at=now, category_id=child.id)

    out = await DashboardService(session).get(default_user)

    assert out.kpi.article_total == 1
    assert out.kpi.month_label == "我的近半月发布"
    assert sum(p.count for p in out.daily) == 1
    # 数据泄露（统计到他人文章）会让计数变 2，断言的严格相等即可拦住
    assert [(s.name, s.count) for s in out.categories] == [("土建", 1)]


async def test_superadmin_sees_whole_site(session, default_user, superadmin):
    now = datetime.now()
    await _article(session, user_id=default_user.id, title="a", create_at=now)
    await _article(session, user_id=superadmin.id, title="b", create_at=now)

    out = await DashboardService(session).get(superadmin)

    assert out.kpi.article_total == 2
    assert out.kpi.month_label == "本月新增文章"


async def test_categories_capped_at_five_plus_other(session, default_user):
    """6 个二级分类各 1 篇 → 前 5 + 其他(1)，总和守恒"""
    now = datetime.now()
    parent = Category(name="施工", parent_id=0, sort=0)
    session.add(parent)
    await session.flush()
    for i in range(6):
        c = Category(name=f"c{i}", parent_id=parent.id, sort=i)
        session.add(c)
        await session.flush()
        await _article(session, user_id=default_user.id, title=f"t{i}", create_at=now, category_id=c.id)

    out = await DashboardService(session).get(default_user)

    assert len(out.categories) == 6
    assert out.categories[-1].name == "其他"
    assert out.categories[-1].count == 1
    assert sum(s.count for s in out.categories) == 6


async def test_activities_latest_eight_scoped_to_user(session, default_user, superadmin):
    """最近活动只取本人、最多 8 条、时间倒序"""
    for i in range(10):
        await OperationLogCrud(session).add(
            action="create_article", object_type="article", object_id=f"o{i}",
            object_name=f"t{i}", operator_id=default_user.id, operator_name="管理员",
            client_ip="127.0.0.1",
        )
    await OperationLogCrud(session).add(
        action="delete_article", object_type="article", object_id="x",
        operator_id=superadmin.id, operator_name="超管",
    )

    out = await DashboardService(session).get(default_user)

    assert len(out.activities) == 8
    assert all(a.operator_name == "管理员" for a in out.activities)
    times = [a.created_at for a in out.activities]
    assert times == sorted(times, reverse=True)
    # 响应序列化口径由 ActivityOut.field_serializer 决定，断言格式为 YYYY-MM-DD HH:MM:SS
    dumped = out.model_dump(mode="json")["activities"]
    assert all(
        re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", a["created_at"])
        for a in dumped
    )
