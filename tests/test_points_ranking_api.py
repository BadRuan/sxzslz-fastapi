"""积分进阶接口：公开资料、流水分页、榜单、管理员调分。"""


async def _adjust(client, headers, user_id: int, points: int, reason: str = "测试调分"):
    return await client.post(
        "/points/adjust",
        json={"user_id": user_id, "points": points, "reason": reason},
        headers=headers,
    )


# ---------- 公开资料 ----------


async def test_profile_points_public(client, default_user, superadmin_headers):
    """任何人可查他人积分概览；不存在的用户 404"""
    await _adjust(client, superadmin_headers, default_user.id, 120)

    resp = await client.get(f"/points/users/{default_user.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["user_id"] == default_user.id
    assert body["nickname"] == default_user.nickname
    assert body["slug"] == default_user.slug
    assert body["total_points"] == 120
    assert body["level"] == 2
    assert body["level_points"] == 100
    assert body["level_name"] == "撰稿人"

    assert (await client.get("/points/users/9999")).status_code == 404


# ---------- 流水 ----------


async def test_records_paginated(client, default_user, superadmin_headers, auth_headers):
    """只看本人流水，按时间倒序分页"""
    await _adjust(client, superadmin_headers, default_user.id, 30, "第一次")
    await _adjust(client, superadmin_headers, default_user.id, 70, "第二次")

    resp = await client.get("/points/records?page=1&page_size=1", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert body["page"] == 1
    assert body["page_size"] == 1
    assert body["has_next"] is True
    assert body["data"][0]["points"] == 70
    assert body["data"][0]["reason"] == "第二次"
    assert body["data"][0]["source"] == "admin"

    second = await client.get(
        "/points/records?page=2&page_size=1", headers=auth_headers
    )
    assert second.json()["data"][0]["points"] == 30


async def test_records_requires_auth(client):
    assert (await client.get("/points/records")).status_code == 401


# ---------- 榜单 ----------


async def test_ranking_order_and_rank(
    client, default_user, superadmin, superadmin_headers
):
    """按积分倒序，rank 从 1 连续编号；匿名可访问"""
    await _adjust(client, superadmin_headers, default_user.id, 200)
    await _adjust(client, superadmin_headers, superadmin.id, 500)

    resp = await client.get("/points/ranking?period=total&limit=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["period"] == "total"
    items = body["items"]
    assert [i["user_id"] for i in items[:2]] == [superadmin.id, default_user.id]
    assert [i["rank"] for i in items[:2]] == [1, 2]
    assert items[0]["points"] == 500
    assert items[0]["level"] == 3
    assert items[0]["level_points"] == 500
    assert items[0]["level_name"] == "活跃作者"
    assert all(i["points"] > 0 for i in items)


async def test_ranking_period_invalid_422(client):
    assert (await client.get("/points/ranking?period=year")).status_code == 422


async def test_ranking_limit_bounds(client):
    assert (await client.get("/points/ranking?limit=0")).status_code == 422
    assert (await client.get("/points/ranking?limit=101")).status_code == 422


async def test_me_requires_auth(client):
    assert (await client.get("/points/me")).status_code == 401


# ---------- 管理员调分 ----------


async def test_adjust_by_superadmin(client, default_user, superadmin_headers):
    """超管调分写 admin 流水，同步汇总"""
    resp = await _adjust(client, superadmin_headers, default_user.id, 50, "优质内容")
    assert resp.status_code == 201
    record = resp.json()
    assert record["points"] == 50
    assert record["source"] == "admin"
    assert record["action"] == "admin_adjust"
    assert record["reason"] == "优质内容"
    assert record["dedup_key"] is None

    summary = await client.get(f"/points/users/{default_user.id}")
    assert summary.json()["total_points"] == 50


async def test_adjust_negative_truncates_at_zero(
    client, default_user, superadmin_headers, auth_headers
):
    """扣分不能把总分扣成负数：total 截断 0，日/月按实际变动计"""
    await _adjust(client, superadmin_headers, default_user.id, 30)
    resp = await _adjust(client, superadmin_headers, default_user.id, -100)
    assert resp.status_code == 201
    assert resp.json()["points"] == -100

    body = (await client.get("/points/me", headers=auth_headers)).json()
    assert body["total_points"] == 0
    assert body["day_points"] == 0
    assert body["month_points"] == 0


async def test_adjust_requires_superadmin(client, default_user, auth_headers):
    resp = await _adjust(client, auth_headers, default_user.id, 10)
    assert resp.status_code == 403


async def test_adjust_reason_required(client, default_user, superadmin_headers):
    resp = await client.post(
        "/points/adjust",
        json={"user_id": default_user.id, "points": 10, "reason": ""},
        headers=superadmin_headers,
    )
    assert resp.status_code == 422


async def test_adjust_zero_points_422(client, default_user, superadmin_headers):
    resp = await _adjust(client, superadmin_headers, default_user.id, 0)
    assert resp.status_code == 422


async def test_adjust_unknown_user_404(client, superadmin_headers):
    resp = await _adjust(client, superadmin_headers, 9999, 10)
    assert resp.status_code == 404
