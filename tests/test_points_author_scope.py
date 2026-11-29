"""权属与积分口径回归：积分归文章作者，改权属不影响已有积分。"""
from sqlmodel import select

from app.dao import CategoryCrud
from app.model import Article, PointRecord, PointSummary


async def _level2_category(session):
    """建一个可用于关联文章的二级分类"""
    crud = CategoryCrud(session)
    parent = await crud.create(name="权属父", parent_id=0, sort=0)
    return await crud.create(name="权属子", parent_id=parent.id, sort=0)


async def test_superadmin_publish_for_author_awards_author(
    client, session, default_user, superadmin, superadmin_headers, auth_headers
):
    """超管指定 user_id 代发：publish 流水记在作者，超管本人无流水"""
    cat = await _level2_category(session)

    resp = await client.post(
        "/articles/",
        json={
            "title": "超管代发",
            "content": "正文",
            "user_id": default_user.id,
            "category_ids": [cat.id],
        },
        headers=superadmin_headers,
    )
    assert resp.status_code == 201
    assert resp.json()["user"]["id"] == default_user.id

    author_points = (await client.get("/points/me", headers=auth_headers)).json()
    assert author_points["total_points"] == 10
    author_records = (await client.get("/points/records", headers=auth_headers)).json()
    assert [r["action"] for r in author_records["data"]] == ["publish"]
    assert author_records["data"][0]["article_id"] == resp.json()["id"]

    superadmin_points = (
        await client.get("/points/me", headers=superadmin_headers)
    ).json()
    assert superadmin_points["total_points"] == 0
    superadmin_records = (
        await client.get(
            f"/points/records?user_id={superadmin.id}", headers=superadmin_headers
        )
    ).json()
    assert superadmin_records["total"] == 0


async def test_superadmin_patch_author_does_not_change_points(
    client, session, default_user, superadmin, superadmin_headers, auth_headers
):
    """超管 PATCH 改 user_id：全库流水行数与各用户总分不变"""
    cat = await _level2_category(session)
    created = await client.post(
        "/articles/",
        json={"title": "改权属", "content": "正文", "category_ids": [cat.id]},
        headers=auth_headers,
    )
    assert created.status_code == 201
    slug = created.json()["slug"]

    async def snapshot():
        records = (await session.exec(select(PointRecord))).all()
        summaries = (await session.exec(select(PointSummary))).all()
        return len(records), sorted((s.user_id, s.total_points) for s in summaries)

    before = await snapshot()
    assert before == (1, [(default_user.id, 10)])

    resp = await client.patch(
        f"/articles/{slug}",
        json={"user_id": superadmin.id},
        headers=superadmin_headers,
    )
    assert resp.status_code == 200
    # 同一 session 里 ORM 关系可能仍是旧对象，直接查 user_id 列确认权属已改
    owner = (
        await session.exec(select(Article.user_id).where(Article.slug == slug))
    ).one()
    assert owner == superadmin.id

    assert await snapshot() == before
