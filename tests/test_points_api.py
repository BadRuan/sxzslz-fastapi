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
    """等级阈值：返回 1–6 序号（命中下界升级），满级没有下一档"""
    from app.service.point import level_of

    assert level_of(0) == (1, "见习作者", 100)
    assert level_of(99) == (1, "见习作者", 100)
    assert level_of(100) == (2, "撰稿人", 500)
    assert level_of(499) == (2, "撰稿人", 500)
    assert level_of(500) == (3, "活跃作者", 2000)
    assert level_of(2000) == (4, "优质作者", 5000)
    assert level_of(5000) == (5, "特约作者", 10000)
    assert level_of(10000) == (6, "社区元老", None)
    assert level_of(99999) == (6, "社区元老", None)


async def test_summary_level_number_and_level_points(client, session, default_user, auth_headers):
    """summary 的 level 为 1–6 序号，level_points 为当前档门槛，满级 next=None"""
    from app.dao.point import PointSummaryCrud

    summary = await PointSummaryCrud(session).ensure(default_user.id)
    cases = [
        (0, 1, 0, 100),
        (100, 2, 100, 500),
        (500, 3, 500, 2000),
        (2000, 4, 2000, 5000),
        (5000, 5, 5000, 10000),
        (10000, 6, 10000, None),
    ]
    for total, level, level_points, next_points in cases:
        summary.total_points = total
        session.add(summary)
        await session.flush()

        body = (await client.get("/points/me", headers=auth_headers)).json()
        assert (body["level"], body["level_points"], body["next_level_points"]) == (
            level,
            level_points,
            next_points,
        )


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


async def test_publish_article_awards_10(client, auth_headers):
    """发布文章 → 作者 +10；同一篇重放不会重复计分（dedup_key=publish:{id}）"""
    resp = await client.post(
        "/articles/", json={"title": "积分文章", "content": "正文"}, headers=auth_headers
    )
    assert resp.status_code == 201

    me = await client.get("/points/me", headers=auth_headers)
    assert me.status_code == 200
    assert me.json()["total_points"] == 10


async def test_like_awards_author(client, auth_headers):
    """被点赞 → 作者 +round(5*Q)，Q 取点赞后的赞数（这里 like=1, view=0）"""
    from app.service.point import quality_factor

    resp = await client.post(
        "/articles/", json={"title": "点赞文章", "content": "正文"}, headers=auth_headers
    )
    slug = resp.json()["slug"]

    liked = await client.post(f"/articles/{slug}/like")
    assert liked.status_code == 200

    me = await client.get("/points/me", headers=auth_headers)
    assert me.json()["total_points"] == 10 + max(1, round(5 * quality_factor(1, 0)))


async def test_view_every_5_awards(client, auth_headers):
    """每满 5 次阅读给作者 +1；第 5 次与第 10 次各加一次"""
    resp = await client.post(
        "/articles/", json={"title": "阅读文章", "content": "正文"}, headers=auth_headers
    )
    slug = resp.json()["slug"]

    for _ in range(4):
        assert (await client.get(f"/articles/{slug}")).status_code == 200
    me = await client.get("/points/me", headers=auth_headers)
    assert me.json()["total_points"] == 10

    assert (await client.get(f"/articles/{slug}")).status_code == 200
    me = await client.get("/points/me", headers=auth_headers)
    assert me.json()["total_points"] == 11

    for _ in range(5):
        assert (await client.get(f"/articles/{slug}")).status_code == 200
    me = await client.get("/points/me", headers=auth_headers)
    assert me.json()["total_points"] == 12


async def test_upload_image_and_document(client, auth_headers, tmp_path, monkeypatch):
    """图片 +1、文档 +3；同样内容的图片第二次上传命中 dedup 不再加分"""
    from app.service import document as document_service_module
    from app.service import image as image_service_module
    from app.settings import UploadDir
    from app.utils import genwebp

    raw, preview, docs = tmp_path / "raw", tmp_path / "preview", tmp_path / "doc"
    raw.mkdir()
    preview.mkdir()
    docs.mkdir()
    stub = UploadDir(
        image_raw=str(raw), image_preview=str(preview), document=str(docs)
    )
    monkeypatch.setattr(image_service_module, "upload_dir", stub)
    monkeypatch.setattr(genwebp, "upload_dir", stub)
    monkeypatch.setattr(document_service_module, "upload_dir", stub)

    png = _png_bytes()
    first = await client.post(
        "/image/", files={"file": ("a.png", png, "image/png")}, headers=auth_headers
    )
    assert first.status_code == 200
    me = await client.get("/points/me", headers=auth_headers)
    assert me.json()["total_points"] == 1

    dup = await client.post(
        "/image/", files={"file": ("b.png", png, "image/png")}, headers=auth_headers
    )
    assert dup.status_code == 200
    assert dup.json()["slug"] == first.json()["slug"]
    me = await client.get("/points/me", headers=auth_headers)
    assert me.json()["total_points"] == 1

    doc = await client.post(
        "/document/", files={"file": ("a.txt", b"hello", "text/plain")}, headers=auth_headers
    )
    assert doc.status_code == 200
    me = await client.get("/points/me", headers=auth_headers)
    assert me.json()["total_points"] == 4


def _png_bytes(color=(0, 128, 255)) -> bytes:
    """生成一张 8x8 PNG，用于上传去重用例"""
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buf, format="PNG")
    return buf.getvalue()


# ---------- Task 4：登录计分与账号停用 ----------


async def _login(client, username: str, password: str = "test123"):
    """走真实登录接口，返回响应对象"""
    return await client.post(
        "/auth/login", json={"username": username, "password": password}
    )


async def test_daily_login_awards_once(client, default_user):
    """需求：每日登录 +2，同日重复登录不再加分"""
    resp = await _login(client, "admin")
    assert resp.status_code == 200
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    me = await client.get("/points/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["total_points"] == 2
    assert me.json()["login_streak"] == 1

    assert (await _login(client, "admin")).status_code == 200
    me_again = await client.get("/points/me", headers=headers)
    assert me_again.json()["total_points"] == 2


async def test_login_streak_milestone(client, session, default_user):
    """需求：连续登录第 7 天额外 +20（里程碑不乘质量系数）"""
    default_user.last_login_date = date.today() - timedelta(days=1)
    default_user.login_streak = 6
    session.add(default_user)
    await session.flush()

    resp = await _login(client, "admin")
    assert resp.status_code == 200
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    me = await client.get("/points/me", headers=headers)
    assert me.json()["login_streak"] == 7
    assert me.json()["total_points"] == 22


async def test_inactive_login_rejected(client, session, default_user, auth_headers):
    """需求：停用账户登录 403；停用前的旧 token 访问受保护接口 401"""
    default_user.is_active = False
    session.add(default_user)
    await session.flush()

    resp = await _login(client, "admin")
    assert resp.status_code == 403
    assert resp.json()["detail"] == "账号已停用"

    me = await client.get("/auth/me", headers=auth_headers)
    assert me.status_code == 401
    assert me.json()["detail"] == "账号已停用"


async def test_disable_and_enable_user(
    client, default_user, superadmin, superadmin_headers, auth_headers
):
    """需求：超管停用/启用普通账户；超管账户与普通用户越权均 403"""
    resp = await client.patch(
        f"/users/{default_user.id}/status",
        json={"is_active": False},
        headers=superadmin_headers,
    )
    assert resp.status_code == 200
    assert resp.json() == {"id": default_user.id, "is_active": False}

    resp = await client.patch(
        f"/users/{default_user.id}/status",
        json={"is_active": True},
        headers=superadmin_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["is_active"] is True

    resp = await client.patch(
        f"/users/{superadmin.id}/status",
        json={"is_active": False},
        headers=superadmin_headers,
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "不能停用超级管理员账户"

    resp = await client.patch(
        f"/users/{superadmin.id}/status",
        json={"is_active": False},
        headers=auth_headers,
    )
    assert resp.status_code == 403
