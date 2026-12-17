"""GET /admin/dashboard 的接口契约。"""

from datetime import datetime

from app.model import Article, ArticleCategory, Category


async def test_anonymous_rejected(client):
    res = await client.get("/admin/dashboard")
    assert res.status_code == 401


async def test_superadmin_gets_full_shape(client, superadmin_headers, session, superadmin):
    session.add(Article(title="t", slug="s1", content="x", user_id=superadmin.id,
                        create_at=datetime.now()))
    await session.flush()
    res = await client.get("/admin/dashboard", headers=superadmin_headers)
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"kpi", "daily", "categories", "activities"}
    kpi = body["kpi"]
    for key in ("article_total", "user_total", "month_new_count", "month_label",
                "storage_used_bytes", "storage_total_bytes", "storage_usage_percent",
                "storage_uploads_bytes"):
        assert key in kpi
    assert kpi["article_total"] == 1
    assert len(body["daily"]) == 30


async def test_normal_user_scoped_to_self(client, auth_headers, session, default_user, superadmin):
    now = datetime.now()
    session.add_all([
        Article(title="mine", slug="m1", content="x", user_id=default_user.id, create_at=now),
        Article(title="theirs", slug="m2", content="x", user_id=superadmin.id, create_at=now),
    ])
    await session.flush()
    res = await client.get("/admin/dashboard", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["kpi"]["article_total"] == 1


async def test_empty_db_does_not_500(client, auth_headers):
    res = await client.get("/admin/dashboard", headers=auth_headers)
    assert res.status_code == 200
    body = res.json()
    assert body["categories"] == []
    assert body["activities"] == []
    assert all(p["count"] == 0 for p in body["daily"])


async def test_disk_unreadable_degrades_to_zero(client, auth_headers, monkeypatch):
    async def _raise(root):
        raise OSError("disk gone")

    monkeypatch.setattr("app.service.dashboard.disk_stats", _raise)
    res = await client.get("/admin/dashboard", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["kpi"]["storage_usage_percent"] == 0.0
    assert res.json()["kpi"]["storage_total_bytes"] == 0
    assert res.json()["kpi"]["storage_uploads_bytes"] == 0


async def test_disk_value_error_degrades_to_zero(client, auth_headers, monkeypatch):
    """statvfs 返回值异常（ValueError）同样降级为 0，接口仍 200。"""

    async def _raise(root):
        raise ValueError("invalid statvfs result")

    monkeypatch.setattr("app.service.dashboard.disk_stats", _raise)
    res = await client.get("/admin/dashboard", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["kpi"]["storage_usage_percent"] == 0.0
    assert res.json()["kpi"]["storage_total_bytes"] == 0
    assert res.json()["kpi"]["storage_uploads_bytes"] == 0


async def test_storage_uploads_bytes_passthrough(client, auth_headers, monkeypatch):
    async def _stats(root):
        return 1000, 400, 600, 40.0, 250

    monkeypatch.setattr("app.service.dashboard.disk_stats", _stats)
    res = await client.get("/admin/dashboard", headers=auth_headers)
    assert res.status_code == 200
    kpi = res.json()["kpi"]
    assert kpi["storage_total_bytes"] == 1000
    assert kpi["storage_used_bytes"] == 400
    assert kpi["storage_uploads_bytes"] == 250
    assert kpi["storage_usage_percent"] == 40.0
