"""积分流水可见范围：普通用户恒为本人，超管可看全站或按用户筛选"""


async def test_ordinary_user_cannot_read_other_records(
    client, auth_headers, superadmin_headers, default_user, superadmin
):
    """普通用户带别人的 user_id 也只看自己"""
    # 超管给 default_user 调 7 分，制造一条只属于 default_user 的流水
    created = await client.post(
        "/points/adjust",
        headers=superadmin_headers,
        json={"user_id": default_user.id, "points": 7, "reason": "测试"},
    )
    assert created.status_code == 201
    # 普通用户带别人的 user_id 也只看到自己的
    resp = await client.get(f"/points/records?user_id={superadmin.id}", headers=auth_headers)
    data = resp.json()["data"]
    assert resp.status_code == 200 and data
    assert all(item["user_id"] == default_user.id for item in data)


async def test_superuser_sees_all_and_can_filter(client, superadmin_headers, default_user):
    """超管不传 user_id 看全站，传了按用户筛选"""
    await client.post(
        "/points/adjust",
        json={"user_id": default_user.id, "points": 5, "reason": "加分"},
        headers=superadmin_headers,
    )
    all_resp = await client.get("/points/records", headers=superadmin_headers)
    assert all_resp.status_code == 200
    assert all_resp.json()["total"] >= 1
    filtered = await client.get(
        f"/points/records?user_id={default_user.id}", headers=superadmin_headers
    )
    assert all(item["user_id"] == default_user.id for item in filtered.json()["data"])
    assert filtered.json()["total"] >= 1
