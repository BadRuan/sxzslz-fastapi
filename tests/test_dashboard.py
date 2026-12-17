"""看板两个统计查询的行为：按天分组、按二级分类分组，均已删除文章排除。"""

from datetime import datetime, timedelta

from app.dao.article import ArticleCrud
from app.model import Article, ArticleCategory, Category


async def _add(session, *, user_id, title, create_at, is_deleted=False):
    a = Article(title=title, slug=f"s-{title}", content="x", user_id=user_id,
                create_at=create_at, is_deleted=is_deleted)
    session.add(a)
    await session.flush()
    return a


async def test_count_daily_groups_same_day(session, default_user):
    """同一天两篇 → 该日 count=2；已删除文章不计入；范围外不计入"""
    base = datetime(2026, 1, 10, 9, 0, 0)
    await _add(session, user_id=default_user.id, title="a", create_at=base)
    await _add(session, user_id=default_user.id, title="b", create_at=base + timedelta(hours=5))
    await _add(session, user_id=default_user.id, title="c", create_at=base + timedelta(days=1))
    await _add(session, user_id=default_user.id, title="d", create_at=base, is_deleted=True)
    await _add(session, user_id=default_user.id, title="e", create_at=base - timedelta(days=1))

    got = await ArticleCrud(session).count_daily(
        start_at=base.date(), end_at=(base + timedelta(days=1)).date()
    )

    assert got == {base.date(): 2, (base + timedelta(days=1)).date(): 1}


async def test_count_daily_filters_by_user(session, default_user, superadmin):
    """传 user_id 时只数本人"""
    t = datetime(2026, 2, 1, 12, 0, 0)
    await _add(session, user_id=default_user.id, title="mine", create_at=t)
    await _add(session, user_id=superadmin.id, title="other", create_at=t)

    got = await ArticleCrud(session).count_daily(
        start_at=t.date(), end_at=t.date(), user_id=default_user.id
    )

    assert got == {t.date(): 1}


async def test_count_by_category_aggregates_secondary(session, default_user):
    """每篇文章对其每个二级分类各计一次；一级分类与无分类文章不出现"""
    parent = Category(name="主体工程", parent_id=0, sort=1)
    session.add(parent)
    await session.flush()
    c1 = Category(name="土建", parent_id=parent.id, sort=1)
    c2 = Category(name="机电", parent_id=parent.id, sort=2)
    session.add_all([c1, c2])
    await session.flush()
    a1 = await _add(session, user_id=default_user.id, title="x1", create_at=datetime.now())
    a2 = await _add(session, user_id=default_user.id, title="x2", create_at=datetime.now())
    await _add(session, user_id=default_user.id, title="x3", create_at=datetime.now())  # 无分类
    session.add_all([
        ArticleCategory(article_id=a1.id, category_id=c1.id),
        ArticleCategory(article_id=a2.id, category_id=c1.id),
        ArticleCategory(article_id=a2.id, category_id=c2.id),
    ])
    await session.flush()

    stats = await ArticleCrud(session).count_by_category()

    assert not any(s.name == "主体工程" for s in stats)
    assert [(s.name, s.count) for s in stats] == [("土建", 2), ("机电", 1)]


async def test_count_by_category_empty_db(session):
    """空库返回空列表，不抛异常"""
    assert await ArticleCrud(session).count_by_category() == []


async def test_count_by_category_keeps_same_name_under_different_parents(session, default_user):
    """分类名允许重名：不同父级下的同名二级分类必须分开统计，不能合并"""
    p1 = Category(name="主体工程", parent_id=0, sort=1)
    p2 = Category(name="附属工程", parent_id=0, sort=2)
    session.add_all([p1, p2])
    await session.flush()
    c1 = Category(name="土建", parent_id=p1.id, sort=1)
    c2 = Category(name="土建", parent_id=p2.id, sort=1)
    session.add_all([c1, c2])
    await session.flush()
    a1 = await _add(session, user_id=default_user.id, title="y1", create_at=datetime.now())
    a2 = await _add(session, user_id=default_user.id, title="y2", create_at=datetime.now())
    a3 = await _add(session, user_id=default_user.id, title="y3", create_at=datetime.now())
    session.add_all([
        ArticleCategory(article_id=a1.id, category_id=c1.id),
        ArticleCategory(article_id=a2.id, category_id=c1.id),
        ArticleCategory(article_id=a3.id, category_id=c2.id),
    ])
    await session.flush()

    stats = await ArticleCrud(session).count_by_category()

    assert [(s.name, s.count) for s in stats] == [("土建", 2), ("土建", 1)]
