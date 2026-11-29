"""历史积分回填：口径、幂等与日/月分不污染"""
from app.dao.point import PointCrud, PointSummaryCrud
from app.model import Article, Document, Image
from app.service.point import PointService


async def _seed(session, user_id: int) -> None:
    session.add(
        Article(
            slug=f"a{user_id}",
            title="t",
            content="c",
            user_id=user_id,
            view_count=50,
            like_count=2,
        )
    )
    session.add(
        Article(
            slug=f"d{user_id}",
            title="t",
            content="c",
            user_id=user_id,
            view_count=1000,
            like_count=100,
            is_deleted=True,
        )
    )  # 软删不计
    session.add(
        Image(
            slug=f"i{user_id}",
            raw_filename="a.jpg",
            mime_type="image/jpeg",
            size_bytes=1,
            user_id=user_id,
        )
    )
    session.add(
        Document(
            slug=f"o{user_id}",
            raw_filename="a.pdf",
            mime_type="application/pdf",
            size_bytes=1,
            user_id=user_id,
        )
    )
    await session.commit()


async def test_backfill_points_and_idempotent(session, default_user):
    # 先取 id：commit 会过期 ORM 实例，之后再读会触发同步懒加载（MissingGreenlet）
    user_id = default_user.id
    await _seed(session, user_id)
    report = await PointService(session).backfill()
    await session.commit()
    item = next(i for i in report.items if i.user_id == user_id)
    assert item.points == 10 + 50 // 5 + 5 * 2 + 1 + 3  # 34
    assert item.skipped is False
    summary = await PointSummaryCrud(session).get_by_user(user_id)
    assert summary.total_points == 34 and summary.day_points == 0 and summary.month_points == 0

    again = await PointService(session).backfill()
    await session.commit()
    assert next(i for i in again.items if i.user_id == user_id).skipped is True
    summary = await PointSummaryCrud(session).get_by_user(user_id)
    assert summary.total_points == 34
    records = await PointCrud(session).list_records(user_id, 1, 10)
    assert records[1] == 1
