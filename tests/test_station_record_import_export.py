"""泵站运行记录 xlsx 导入导出 API 契约测试（oracle.md §导入导出）。

覆盖：三端点鉴权 401 / 模板（表头+示例行，openpyxl 可重读）/ 导出（表头一致、
时间格式、可见性收敛、超限 400）/ 导入（合法行入库、run_hours 服务端计算、
错误行报告、缺必填列 400、非法文件 400、created_by=导入者、不去重）。
"""

import io
import re

from datetime import datetime, timedelta
from urllib.parse import unquote

from openpyxl import Workbook, load_workbook
from sqlmodel import func, select

from app.auth import create_access_token
from app.model import StationRecord, User
from app.service.station_record import EXPORT_HEADERS, EXCEL_MIME

TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

# 与模板一致的中文表头（13 列，oracle.md 精确抄录；导入忽略「运行小时」列）
HEADERS = list(EXPORT_HEADERS)


def _xlsx_bytes(rows, headers=None) -> bytes:
    """rows: 数据行（13 元组/列表）；headers 缺省用标准表头。"""
    wb = Workbook()
    ws = wb.active
    ws.append(headers if headers is not None else HEADERS)
    for row in rows:
        ws.append(list(row))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _valid_row(
    station="藏墩二站",
    started="2026-01-02 08:00:00",
    ended="2026-01-02 10:30:00",
    run_hours="999",  # 文件值应被忽略，服务端计算 2.5
    voltage=380.0,
    current=50.0,
    run_status="正常",
    operator="张三",
) -> list:
    return [
        station,
        started,
        ended,
        run_hours,
        1.5,  # 进水池水位
        2.0,  # 出水池水位
        0.5,  # 净扬程
        voltage,
        current,
        60,  # 机温
        2.1,  # 水泵流量
        run_status,
        operator,
    ]


async def _other_user_headers(session) -> dict:
    """第二个普通账号（沿用 test_station_record_api 的建号方式）。"""
    other = User.create_user(
        username="other_import_export", nickname="另一个", password="test123"
    )
    session.add(other)
    await session.flush()
    return {"Authorization": f"Bearer {create_access_token(other.id)}"}

async def _create_record(client, headers, **overrides):
    payload = {
        "station_name": "藏墩二站",
        "started_at": "2026-01-01T08:00:00",
        "ended_at": "2026-01-01T18:30:00",
        "voltage": 380.0,
        "current": 12.5,
        "operator": "管理员",
    }
    payload.update(overrides)
    resp = await client.post("/station-records/", json=payload, headers=headers)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


async def _import(client, headers, content, filename="import.xlsx"):
    return await client.post(
        "/station-records/import",
        files={"file": (filename, content, EXCEL_MIME)},
        headers=headers,
    )


# ---------- 鉴权 ----------

async def test_import_export_template_require_auth(client):
    assert (await client.get("/station-records/export")).status_code == 401
    assert (await client.get("/station-records/template")).status_code == 401
    resp = await client.post(
        "/station-records/import",
        files={"file": ("a.xlsx", _xlsx_bytes([]), EXCEL_MIME)},
    )
    assert resp.status_code == 401


# ---------- 模板 ----------

async def test_template_headers_and_example_row(client, auth_headers):
    resp = await client.get("/station-records/template", headers=auth_headers)
    assert resp.status_code == 200
    assert EXCEL_MIME in resp.headers["content-type"]
    assert "运行记录导入模板.xlsx" in unquote(resp.headers["content-disposition"])

    wb = load_workbook(io.BytesIO(resp.content), read_only=True)
    try:
        ws = wb.active
        assert [c.value for c in next(ws.iter_rows(max_row=1))] == HEADERS
        # 示例行：示例站名 + 运行小时列标注自动计算
        example = next(ws.iter_rows(min_row=2, max_row=2))
        assert example[0].value == "藏墩二站"
        assert example[3].value == "自动计算，无需填写"
    finally:
        wb.close()


# ---------- 导出 ----------

async def test_export_visibility_format_and_filter(
    client, session, auth_headers, superadmin_headers
):
    await _create_record(client, auth_headers)  # default_user：藏墩二站
    other_headers = await _other_user_headers(session)
    await _create_record(
        client,
        other_headers,
        station_name="大桥泵站",
        started_at="2026-02-01T08:00:00",
        ended_at="2026-02-01T18:30:00",
    )

    # 普通用户：仅本人记录
    resp = await client.get("/station-records/export", headers=auth_headers)
    assert resp.status_code == 200
    wb = load_workbook(io.BytesIO(resp.content), read_only=True)
    try:
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    assert rows[0] == tuple(HEADERS)
    assert len(rows) == 2  # 表头 + 1 条本人记录
    assert rows[1][0] == "藏墩二站"
    assert TIME_RE.match(str(rows[1][1]))
    assert TIME_RE.match(str(rows[1][2]))
    assert rows[1][3] == 10.5  # 08:00:00 → 18:30:00

    # 超管：全量
    resp = await client.get("/station-records/export", headers=superadmin_headers)
    assert resp.status_code == 200
    wb = load_workbook(io.BytesIO(resp.content), read_only=True)
    try:
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    assert len(rows) == 3  # 表头 + 2 条全量

    # 超管 + 筛选：仅大桥泵站
    resp = await client.get(
        "/station-records/export", params={"station_name": "大桥泵站"}, headers=superadmin_headers
    )
    assert resp.status_code == 200
    wb = load_workbook(io.BytesIO(resp.content), read_only=True)
    try:
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    assert [r[0] for r in rows[1:]] == ["大桥泵站"]


async def test_export_over_limit_400(client, session, superadmin, superadmin_headers):
    # 直接批量造 10001 条（绕过接口，仅用于触发上限）
    from app.model import StationRecord

    base = datetime(2026, 3, 1, 8, 0, 0)
    records = [
        StationRecord(
            station_name="藏墩二站",
            started_at=base + timedelta(minutes=i),
            ended_at=base + timedelta(minutes=i + 60),
            run_hours=1.0,
            voltage=380.0,
            current=10.0,
            run_status="正常",
            operator="批量",
            created_by=superadmin.id,
        )
        for i in range(10_001)
    ]
    session.add_all(records)
    await session.flush()

    resp = await client.get("/station-records/export", headers=superadmin_headers)
    assert resp.status_code == 400
    assert "10000" in resp.json()["detail"]


# ---------- 导入 ----------

async def test_import_valid_rows_computes_run_hours_and_created_by(
    client, session, auth_headers, default_user
):
    content = _xlsx_bytes(
        [
            _valid_row(),
            _valid_row(
                station="大桥泵站",
                started="2026-01-03 09:00:00",
                ended="2026-01-03 11:30:00",
                run_hours=999,
            ),
        ]
    )
    resp = await _import(client, auth_headers, content)
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"imported": 2, "errors": []}

    rows = (
        await session.exec(
            select(StationRecord).order_by(StationRecord.id)
        )
    ).all()
    assert len(rows) == 2
    # run_hours 服务端计算，忽略文件值 999
    assert rows[0].run_hours == 2.5
    assert rows[1].run_hours == 2.5
    assert rows[0].station_name == "藏墩二站"
    assert rows[1].station_name == "大桥泵站"
    # created_by = 导入者
    assert all(r.created_by == default_user.id for r in rows)


async def test_import_row_errors_reported(client, session, auth_headers):
    rows = [
        _valid_row(),  # 合法
        _valid_row(station="不存在的泵站"),  # 非法站名
        _valid_row(started="2026-01-04 10:00:00", ended="2026-01-04 09:00:00"),  # 时间倒挂
        _valid_row(run_status="未知"),  # 非法状态
        _valid_row(operator=""),  # 缺必填
    ]
    resp = await _import(client, auth_headers, _xlsx_bytes(rows))
    assert resp.status_code == 200
    body = resp.json()
    assert body["imported"] == 1
    reasons = {e["row"]: e["reason"] for e in body["errors"]}
    assert set(reasons) == {3, 4, 5, 6}
    assert "无效的泵站名称" in reasons[3]
    assert "结束时间必须晚于开始时间" in reasons[4]
    assert "无效的运行情况" in reasons[5]
    assert "值班人员不能为空" in reasons[6]


async def test_import_missing_required_header_400(client, auth_headers):
    headers = [h for h in HEADERS if h != "电压(V)"]
    resp = await _import(client, auth_headers, _xlsx_bytes([_valid_row()], headers=headers))
    assert resp.status_code == 400
    assert "表头缺少必填列" in resp.json()["detail"]
    assert "电压" in resp.json()["detail"]


async def test_import_invalid_file_400(client, auth_headers):
    resp = await _import(client, auth_headers, b"not an xlsx at all")
    assert resp.status_code == 400
    assert "无效的 Excel 文件" in resp.json()["detail"]

    resp = await _import(client, auth_headers, b"")
    assert resp.status_code == 400
    assert "文件为空" in resp.json()["detail"]


async def test_import_no_dedup_direct_insert(client, session, auth_headers, default_user):
    content = _xlsx_bytes([_valid_row()])
    first = await _import(client, auth_headers, content)
    second = await _import(client, auth_headers, content)
    assert first.json()["imported"] == 1
    assert second.json()["imported"] == 1

    total = (
        await session.exec(select(func.count()).select_from(StationRecord))
    ).one()
    assert total == 2  # 不去重、直接插入


async def test_import_db_error_rolls_back_whole_batch(
    client, session, auth_headers, monkeypatch
):
    """DB 级异常：整批回滚，不落任何行，返回 400 明确错误。"""
    from app.dao import StationRecordCrud

    def _boom(self, records):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(StationRecordCrud, "add_many", _boom)
    content = _xlsx_bytes([_valid_row(), _valid_row(station="大桥泵站")])
    resp = await _import(client, auth_headers, content)
    assert resp.status_code == 400
    assert "数据库错误" in resp.json()["detail"]

    total = (
        await session.exec(select(func.count()).select_from(StationRecord))
    ).one()
    assert total == 0  # 整批回滚，一行未落


async def test_import_over_row_limit_400(client, auth_headers):
    """与导出上限对称：超过 10000 条数据行 → 400，提示分批导入。"""
    base = datetime(2026, 3, 2, 8, 0, 0)
    rows = [
        _valid_row(
            started=base.strftime("%Y-%m-%d %H:%M:%S"),
            ended=(base + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S"),
        )
        for _ in range(10_001)
    ]
    resp = await _import(client, auth_headers, _xlsx_bytes(rows))
    assert resp.status_code == 400
    assert "10000" in resp.json()["detail"]
    assert "分批导入" in resp.json()["detail"]


async def test_import_over_size_limit_400(client, auth_headers, monkeypatch):
    """文件超过 MAX_IMPORT_FILE_SIZE_MB → 400。"""
    import app.service.station_record as service_module

    monkeypatch.setattr(service_module.settings, "MAX_IMPORT_FILE_SIZE_MB", 0)
    resp = await _import(client, auth_headers, _xlsx_bytes([_valid_row()]))
    assert resp.status_code == 400
    assert "文件大小超过" in resp.json()["detail"]
