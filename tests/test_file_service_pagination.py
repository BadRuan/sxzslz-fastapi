from app.dao import DocumentCrud, ImageCrud
from app.model import Document, Image
from app.service import DocumentService, ImageService


async def _seed_images(session, n: int) -> None:
    for i in range(n):
        session.add(
            Image(
                raw_filename=f"img{i}.png",
                slug=f"slug{i}.png",
                mime_type="image/png",
                size_bytes=10,
                user_id=1,
            )
        )
    await session.flush()


async def _seed_documents(session, n: int) -> None:
    for i in range(n):
        session.add(
            Document(
                raw_filename=f"doc{i}.pdf",
                slug=f"slug{i}.pdf",
                mime_type="application/pdf",
                size_bytes=10,
                user_id=1,
            )
        )
    await session.flush()


async def test_image_list_has_next_true_when_more_pages(session):
    await _seed_images(session, 3)
    service = ImageService(session)
    page = await service.list_paginated(page=1, page_size=2)
    assert page.has_next is True
    assert page.total == 3
    assert len(page.data) == 2


async def test_image_list_has_next_false_on_last_page(session):
    await _seed_images(session, 3)
    service = ImageService(session)
    page = await service.list_paginated(page=2, page_size=2)
    assert page.has_next is False
    assert len(page.data) == 1


async def test_document_list_has_next_empty(session):
    service = DocumentService(session)
    page = await service.list_paginated(page=1, page_size=10)
    assert page.has_next is False
    assert page.total == 0
    assert page.data == []


async def test_document_list_has_next_boundary_exact_multiple(session):
    await _seed_documents(session, 4)
    service = DocumentService(session)
    page = await service.list_paginated(page=2, page_size=2)
    assert page.has_next is False
    assert page.total == 4


async def test_document_list_ordered_by_upload_time_desc(session):
    """文档列表默认按上传时间倒序（最新上传在前）"""
    from datetime import datetime, timedelta

    now = datetime.now()
    ages = [timedelta(hours=1), timedelta(hours=3), timedelta(hours=2)]
    for i, age in enumerate(ages):
        session.add(
            Document(
                raw_filename=f"doc{i}.pdf",
                slug=f"slug{i}.pdf",
                mime_type="application/pdf",
                size_bytes=10,
                user_id=1,
                uploaded_at=now - age,
            )
        )
    await session.flush()

    service = DocumentService(session)
    page = await service.list_paginated(page=1, page_size=10)
    assert [d.slug for d in page.data] == ["slug0.pdf", "slug2.pdf", "slug1.pdf"]


async def test_document_list_sort_by_view(session):
    """sort=view 时按浏览量倒序"""
    from app.schema import DocumentSort

    views = [5, 30, 10]
    for i, v in enumerate(views):
        session.add(
            Document(
                raw_filename=f"doc{i}.pdf",
                slug=f"slug{i}.pdf",
                mime_type="application/pdf",
                size_bytes=10,
                user_id=1,
                view=v,
            )
        )
    await session.flush()

    service = DocumentService(session)
    page = await service.list_paginated(page=1, page_size=10, sort=DocumentSort.view)
    assert [d.slug for d in page.data] == ["slug1.pdf", "slug2.pdf", "slug0.pdf"]


async def test_document_list_sort_api_param(client, session, superadmin_headers):
    """API 层：sort 参数可选，非法值 422；列表需登录（超管看全部）"""
    for i, v in enumerate([5, 30]):
        session.add(
            Document(
                raw_filename=f"doc{i}.pdf",
                slug=f"slug{i}.pdf",
                mime_type="application/pdf",
                size_bytes=10,
                user_id=1,
                view=v,
            )
        )
    await session.flush()

    # 默认：上传时间倒序（同批插入，顺序按 SQLite 返回即可，只校验 200 与结构）
    default_resp = await client.get("/document/", headers=superadmin_headers)
    assert default_resp.status_code == 200

    view_resp = await client.get("/document/?sort=view", headers=superadmin_headers)
    assert view_resp.status_code == 200
    assert [d["slug"] for d in view_resp.json()["data"]] == ["slug1.pdf", "slug0.pdf"]

    assert (
        await client.get("/document/?sort=create_at", headers=superadmin_headers)
    ).status_code == 422


async def test_image_list_has_next_beyond_last_page(session):
    """回归 b8e4092（compute has_next）：越界页（page*page_size >= total 且 data 为空）
    必须 has_next=False、total 仍为真实总数。

    自证：修复前实现硬编码 has_next=False，恰好与本例期望同值——但那是"永远 False"
    的退化实现；test_image_list_has_next_true_when_more_pages 会先红。本例补齐
    page_response 统一口径（page*page_size < total）在越界侧的行为，防止有人改用
    bool(data) 推导 has_next（越界页 data 空 → 若用 len(items) 类实现同样出错）。
    """
    await _seed_images(session, 3)
    service = ImageService(session)
    page = await service.list_paginated(page=5, page_size=2)
    assert page.has_next is False
    assert page.total == 3
    assert page.data == []


async def test_document_list_has_next_first_page_of_many(session):
    """回归 b8e4092：首页且还有多页时 has_next=True（跨页链路上游）。

    自证：修复前 document.list_paginated 硬编码 has_next=False，本断言必红。
    """
    await _seed_documents(session, 10)
    service = DocumentService(session)
    page = await service.list_paginated(page=1, page_size=4)
    assert page.has_next is True
    assert page.total == 10
    assert len(page.data) == 4


async def test_overview_api_has_next_uses_total_not_data_length(client, session, superadmin_headers):
    """回归 b8e4092 同类问题（API 面）：聚合分页的 has_next 按 total 计算，
    不能用 len(当页数据) 之类错误推导——聚合行远少于原始记录时两者背离。

    自证：若 overview 式分页以 len(data) > page_size 判断，本页 data=2 ≤ 20 得 False，
    而正确语义（created_at 聚合后 total=3 > page*page_size=... 见下）应为 True。
    """
    from datetime import datetime, timedelta

    from app.model import OperationLog

    base = datetime(2026, 5, 1, 10, 0, 0)
    for i in range(3):
        session.add(
            OperationLog(
                operator_id=1,
                action="create",
                object_type="article",
                object_id=str(i),
                result="success",
                created_at=base + timedelta(days=i),
            )
        )
    await session.flush()

    resp = await client.get("/logs/?page=1&page_size=2", headers=superadmin_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    assert len(body["data"]) == 2
    assert body["has_next"] is True
