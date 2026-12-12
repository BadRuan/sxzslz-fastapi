"""账户头像 API 契约测试：PUT/DELETE /users/me/avatar（oracle.md §头像）。

头像本体上传复用既有 POST /image/ 链路（MIME 白名单/10MB 上限/空文件 400 已由
test_upload_api 覆盖），本文件聚焦绑定/清除/权限/幂等边界：
设置成功更新 avatar_url 并落库 / /auth/me 返回 avatar_url / 非本人图片 403 /
图片不存在 404 / 未登录 401 / 清除幂等（无头像与重复清除均 200 null）。
"""

import io

from PIL import Image

from app.settings import UploadDir
from app.utils import genwebp


def _png_bytes(color=(0, 128, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buf, format="PNG")
    return buf.getvalue()


def _stub_upload_dir(tmp_path, monkeypatch):
    """图片上传落盘目录指到临时目录（与 test_upload_api 相同做法，避免污染 ./uploads）。"""
    from app.service import image as image_service_module

    raw, preview = tmp_path / "raw", tmp_path / "preview"
    raw.mkdir(), preview.mkdir()
    stub = UploadDir(
        image_raw=str(raw),
        image_preview=str(preview),
        document=str(tmp_path / "doc"),
    )
    monkeypatch.setattr(image_service_module, "upload_dir", stub)
    monkeypatch.setattr(genwebp, "upload_dir", stub)


async def _upload_image(client, headers) -> dict:
    resp = await client.post(
        "/image/", files={"file": ("t.png", _png_bytes(), "image/png")}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_avatar_endpoints_require_auth(client):
    resp = await client.put("/users/me/avatar", json={"avatar_slug": "x.png"})
    assert resp.status_code == 401
    resp = await client.delete("/users/me/avatar")
    assert resp.status_code == 401


async def test_set_avatar_updates_me_and_persists(
    client, session, auth_headers, default_user, tmp_path, monkeypatch
):
    _stub_upload_dir(tmp_path, monkeypatch)

    # 未设置头像时 /auth/me 返回 avatar_url=null
    me = await client.get("/auth/me", headers=auth_headers)
    assert me.status_code == 200
    assert me.json()["avatar_url"] is None

    image = await _upload_image(client, auth_headers)
    resp = await client.put(
        "/users/me/avatar", json={"avatar_slug": image["slug"]}, headers=auth_headers
    )
    assert resp.status_code == 200
    assert resp.json() == {"avatar_url": f"/image/{image['slug']}"}

    me = await client.get("/auth/me", headers=auth_headers)
    assert me.status_code == 200
    assert me.json()["avatar_url"] == f"/image/{image['slug']}"

    # 落库：user.avatar_slug 已关联（业务关联，无 DB 外键）
    from sqlmodel import select

    from app.model import User

    rows = (await session.exec(select(User).where(User.id == default_user.id))).all()
    assert len(rows) == 1
    assert rows[0].avatar_slug == image["slug"]


async def test_set_avatar_rejects_others_image(
    client, auth_headers, superadmin_headers, tmp_path, monkeypatch
):
    _stub_upload_dir(tmp_path, monkeypatch)
    superadmin_image = await _upload_image(client, superadmin_headers)
    resp = await client.put(
        "/users/me/avatar",
        json={"avatar_slug": superadmin_image["slug"]},
        headers=auth_headers,
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "只能使用自己上传的图片作为头像"


async def test_set_avatar_unknown_slug_404(client, auth_headers):
    resp = await client.put(
        "/users/me/avatar", json={"avatar_slug": "no-such.png"}, headers=auth_headers
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "图片不存在"


async def test_set_avatar_idempotent_same_slug(
    client, auth_headers, tmp_path, monkeypatch
):
    _stub_upload_dir(tmp_path, monkeypatch)
    image = await _upload_image(client, auth_headers)
    first = await client.put(
        "/users/me/avatar", json={"avatar_slug": image["slug"]}, headers=auth_headers
    )
    second = await client.put(
        "/users/me/avatar", json={"avatar_slug": image["slug"]}, headers=auth_headers
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json() == {"avatar_url": f"/image/{image['slug']}"}


async def test_delete_avatar_idempotent(
    client, auth_headers, tmp_path, monkeypatch
):
    _stub_upload_dir(tmp_path, monkeypatch)

    # 无头像时删除：幂等 200 null（恢复默认 SVG）
    first = await client.delete("/users/me/avatar", headers=auth_headers)
    assert first.status_code == 200
    assert first.json() == {"avatar_url": None}

    # 设置后删除 → null；再次删除仍 null（幂等）
    image = await _upload_image(client, auth_headers)
    await client.put(
        "/users/me/avatar", json={"avatar_slug": image["slug"]}, headers=auth_headers
    )
    second = await client.delete("/users/me/avatar", headers=auth_headers)
    assert second.status_code == 200
    assert second.json() == {"avatar_url": None}
    third = await client.delete("/users/me/avatar", headers=auth_headers)
    assert third.status_code == 200
    assert third.json() == {"avatar_url": None}

    me = await client.get("/auth/me", headers=auth_headers)
    assert me.status_code == 200
    assert me.json()["avatar_url"] is None
