"""泵站运行记录 API 契约测试（独立验证方编写，实现方不得修改断言）。

契约来源：docs/2026-12-08-泵站运行记录-design.md §3–§6、§10。
本文件不导入尚不存在的 app.model / schema / service 符号，RED 阶段应以
HTTP 404（路由未注册）失败，而不是收集期 ImportError。
"""

import re
from datetime import datetime, timedelta

import pytest
from sqlmodel import select

from app.auth import create_access_token
from app.model import User
from app.model.operation_log import OperationLog

# 设计 §4：12 站清单与顺序（全角括号不得改写）
STATION_NAMES = [
    "藏墩二站",
    "藏墩一站",
    "大桥泵站",
    "河南汤站",
    "黄山寺排灌站（老站）",
    "黄山寺排灌站（新站）",
    "老坝泵站",
    "童子圩泵站",
    "新坝泵站",
    "姚郭泵站",
    "雍镇泵站",
    "裕溪泵站",
]

RUN_STATUSES = ("正常", "异常", "停机")
TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

# 设计 §5 字段为 machine_temp；若最终裁决为 temperature，只改这一行。
TEMP_FIELD = "machine_temp"
RECORD_FIELDS = [
    "id",
    "station_name",
    "started_at",
    "ended_at",
    "run_hours",
    "inflow_level",
    "outflow_level",
    "net_head",
    "voltage",
    "current",
    TEMP_FIELD,
    "flow_rate",
    "run_status",
    "operator",
    "created_by",
    "created_at",
]


def _payload(**overrides) -> dict:
    payload = {
        "station_name": "藏墩二站",
        "started_at": "2026-01-01T08:00:00",
        "ended_at": "2026-01-01T18:30:00",
        "voltage": 380.0,
        "current": 12.5,
        "operator": "管理员",
    }
    payload.update(overrides)
    return payload


async def _create(client, headers, **overrides):
    return await client.post(
        "/station-records/", json=_payload(**overrides), headers=headers
    )


async def _other_user_headers(session):
    """第二个普通账号及其 Bearer 头（沿用 conftest 的 User.create_user 建号方式）"""
    other = User.create_user(
        username="operator2", nickname="第二值班员", password="test123"
    )
    session.add(other)
    await session.flush()
    return {"Authorization": f"Bearer {create_access_token(other.id)}"}, other


# ---------- 创建 ----------


async def test_create_record_returns_contract_fields_with_computed_hours(
    client, default_user, auth_headers
):
    """创建 201；created_by 为当前用户；run_hours=10.5（客户端传值被忽略）"""
    resp = await _create(client, auth_headers, run_hours=99.0)  # 设计 §3.3：客户端值忽略
    assert resp.status_code == 201
    body = resp.json()

    missing = [field for field in RECORD_FIELDS if field not in body]
    assert missing == [], f"响应缺少契约字段：{missing}"
    assert body["id"] > 0
    assert body["created_by"] == default_user.id
    assert body["station_name"] == "藏墩二站"
    assert body["operator"] == "管理员"
    assert body["run_hours"] == 10.5
    assert body["run_status"] == "正常"  # 设计 §3.5：缺省默认正常
    assert TIME_RE.match(body["started_at"])
    assert TIME_RE.match(body["ended_at"])
    assert TIME_RE.match(body["created_at"])


async def test_create_record_across_midnight_run_hours(client, auth_headers):
    """跨天：22:00 → 次日 06:00 = 8.0 小时"""
    resp = await _create(
        client,
        auth_headers,
        started_at="2026-01-01T22:00:00",
        ended_at="2026-01-02T06:00:00",
    )
    assert resp.status_code == 201
    assert resp.json()["run_hours"] == 8.0


@pytest.mark.parametrize(
    "field", ["station_name", "started_at", "ended_at", "voltage", "current", "operator"]
)
async def test_create_missing_required_field_422(client, auth_headers, field):
    """六个必填字段逐个缺失 → 422"""
    payload = _payload()
    payload.pop(field)
    resp = await client.post("/station-records/", json=payload, headers=auth_headers)
    assert resp.status_code == 422


async def test_create_invalid_station_name_400(client, auth_headers):
    resp = await _create(client, auth_headers, station_name="测试站")
    assert resp.status_code == 400


@pytest.mark.parametrize(
    "ended_at", ["2026-01-01T08:00:00", "2026-01-01T07:00:00"]
)
async def test_create_ended_at_not_after_started_at_400(
    client, auth_headers, ended_at
):
    """ended_at 必须严格晚于 started_at（相等/更早都 400）"""
    resp = await _create(client, auth_headers, ended_at=ended_at)
    assert resp.status_code == 400


async def test_create_invalid_run_status_400(client, auth_headers):
    resp = await _create(client, auth_headers, run_status="故障")
    assert resp.status_code == 400


# ---------- 公开总览 ----------


async def test_public_overview_anonymous_fixed_12_stations(client):
    """匿名 200；固定 12 条、顺序与设计 §4 一致；无记录时 latest=null、小时=0"""
    resp = await client.get(
        "/station-records/public/overview/", follow_redirects=True
    )
    assert resp.status_code == 200
    body = resp.json()
    assert [row["station_name"] for row in body] == STATION_NAMES
    for row in body:
        assert row["latest_record"] is None
        assert row["month_run_hours"] == 0
        assert row["total_run_hours"] == 0
        assert row["record_count"] == 0


async def test_public_overview_month_and_total_hours(client, auth_headers):
    """本月按 started_at 归属；历史累计含上月；latest_record 取 started_at 最新"""
    now = datetime.now()
    month_start = now.replace(day=1, hour=8, minute=0, second=0, microsecond=0)
    prev_month = (month_start - timedelta(days=1)).replace(
        day=15, hour=20, minute=0, second=0, microsecond=0
    )

    # 先建「本月中最新」的一条，再建更早的两条，以区分 started_at 与 created_at 口径
    latest = await _create(
        client,
        auth_headers,
        started_at=(month_start + timedelta(days=2)).isoformat(),
        ended_at=(month_start + timedelta(days=2, hours=5)).isoformat(),
    )
    prev_record = await _create(
        client,
        auth_headers,
        started_at=prev_month.isoformat(),
        ended_at=(prev_month + timedelta(hours=8)).isoformat(),
    )
    earliest = await _create(
        client,
        auth_headers,
        started_at=month_start.isoformat(),
        ended_at=(month_start + timedelta(hours=10.5)).isoformat(),
    )
    assert (
        latest.status_code
        == prev_record.status_code
        == earliest.status_code
        == 201
    )

    resp = await client.get(
        "/station-records/public/overview/", follow_redirects=True
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 12
    row = next(item for item in body if item["station_name"] == "藏墩二站")
    assert row["month_run_hours"] == 15.5  # day3 5h + day1 10.5h
    assert row["total_run_hours"] == 23.5
    assert row["record_count"] == 3
    assert row["latest_record"]["id"] == latest.json()["id"]
    assert TIME_RE.match(row["latest_record"]["started_at"])
    # 无记录的站仍为 0 / null
    other = next(item for item in body if item["station_name"] == "藏墩一站")
    assert other["latest_record"] is None
    assert other["record_count"] == 0


# ---------- 公开明细分页 ----------


async def test_public_list_anonymous_sees_all_creators(
    client, default_user, auth_headers, session
):
    """公开列表不收敛账号：匿名可见任意账号上传的记录"""
    other_headers, other = await _other_user_headers(session)

    mine = await _create(client, auth_headers)
    theirs = await _create(client, other_headers, station_name="大桥泵站")
    assert mine.status_code == theirs.status_code == 201

    resp = await client.get("/station-records/public/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert {row["created_by"] for row in body["data"]} == {
        default_user.id,
        other.id,
    }


async def test_public_list_filters_and_pagination(
    client, auth_headers, session
):
    other_headers, _ = await _other_user_headers(session)
    await _create(
        client,
        auth_headers,
        started_at="2026-01-01T08:00:00",
        ended_at="2026-01-01T18:30:00",
    )
    await _create(
        client,
        other_headers,
        station_name="大桥泵站",
        run_status="异常",
        started_at="2026-02-01T08:00:00",
        ended_at="2026-02-01T10:00:00",
    )
    await _create(
        client,
        other_headers,
        station_name="大桥泵站",
        started_at="2026-03-01T08:00:00",
        ended_at="2026-03-01T09:00:00",
    )

    by_station = await client.get(
        "/station-records/public/", params={"station_name": "大桥泵站"}
    )
    assert by_station.status_code == 200
    assert by_station.json()["total"] == 2

    by_status = await client.get(
        "/station-records/public/", params={"run_status": "异常"}
    )
    assert by_status.status_code == 200
    assert by_status.json()["total"] == 1
    assert by_status.json()["data"][0]["run_status"] == "异常"

    combined = await client.get(
        "/station-records/public/",
        params={"station_name": "大桥泵站", "run_status": "正常"},
    )
    assert combined.json()["total"] == 1

    page1 = await client.get(
        "/station-records/public/", params={"page": 1, "page_size": 2}
    )
    meta = page1.json()
    assert meta["total"] == 3
    assert meta["page"] == 1
    assert meta["page_size"] == 2
    assert meta["total_pages"] == 2
    assert meta["has_next"] is True
    assert len(meta["data"]) == 2
    # 排序 started_at DESC：3 月 → 2 月
    assert meta["data"][0]["started_at"].startswith("2026-03-01")
    assert meta["data"][1]["started_at"].startswith("2026-02-01")

    page2 = await client.get(
        "/station-records/public/", params={"page": 2, "page_size": 2}
    )
    assert page2.json()["has_next"] is False
    assert len(page2.json()["data"]) == 1


# ---------- 管理列表 ----------


async def test_admin_list_requires_auth(client):
    assert (await client.get("/station-records/")).status_code == 401


async def test_admin_list_normal_user_only_sees_own(
    client, default_user, auth_headers, session
):
    other_headers, _ = await _other_user_headers(session)
    mine = await _create(client, auth_headers)
    theirs = await _create(client, other_headers, station_name="大桥泵站")

    resp = await client.get("/station-records/", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["data"][0]["id"] == mine.json()["id"]
    assert body["data"][0]["created_by"] == default_user.id


async def test_admin_list_superadmin_sees_all_and_filters(
    client, superadmin_headers, auth_headers, session
):
    await _create(client, auth_headers, station_name="大桥泵站", run_status="异常")
    await _create(client, superadmin_headers)

    all_resp = await client.get("/station-records/", headers=superadmin_headers)
    assert all_resp.status_code == 200
    assert all_resp.json()["total"] == 2

    by_station = await client.get(
        "/station-records/",
        params={"station_name": "大桥泵站"},
        headers=superadmin_headers,
    )
    assert by_station.json()["total"] == 1
    assert by_station.json()["data"][0]["run_status"] == "异常"

    by_status = await client.get(
        "/station-records/", params={"run_status": "正常"}, headers=superadmin_headers
    )
    assert by_status.json()["total"] == 1


# ---------- 修改 ----------


async def test_patch_owner_updates_times_and_recomputes_run_hours(
    client, auth_headers
):
    created = await _create(client, auth_headers)  # 08:00–18:30 = 10.5
    assert created.status_code == 201

    resp = await client.patch(
        f"/station-records/{created.json()['id']}",
        json={
            "started_at": "2026-01-01T09:00:00",
            "ended_at": "2026-01-01T17:30:00",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["run_hours"] == 8.5
    assert body["started_at"] == "2026-01-01 09:00:00"
    assert body["ended_at"] == "2026-01-01 17:30:00"


async def test_patch_partial_field_keeps_run_hours(client, auth_headers):
    """部分更新只改 voltage，run_hours 不被重算成 0"""
    created = await _create(client, auth_headers)
    resp = await client.patch(
        f"/station-records/{created.json()['id']}",
        json={"voltage": 400.0},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["voltage"] == 400.0
    assert resp.json()["run_hours"] == 10.5


async def test_patch_other_users_record_403(client, auth_headers, session):
    other_headers, _ = await _other_user_headers(session)
    theirs = await _create(client, other_headers)
    resp = await client.patch(
        f"/station-records/{theirs.json()['id']}",
        json={"voltage": 400.0},
        headers=auth_headers,
    )
    assert resp.status_code == 403


async def test_patch_superadmin_can_update_any_record(
    client, superadmin_headers, auth_headers
):
    created = await _create(client, auth_headers)
    resp = await client.patch(
        f"/station-records/{created.json()['id']}",
        json={"operator": "超管代改"},
        headers=superadmin_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["operator"] == "超管代改"


async def test_patch_null_clears_optional_field(client, auth_headers):
    created = await _create(
        client, auth_headers, inflow_level=12.34, net_head=5.6
    )
    resp = await client.patch(
        f"/station-records/{created.json()['id']}",
        json={"inflow_level": None, "net_head": None},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["inflow_level"] is None
    assert body["net_head"] is None

    listed = await client.get("/station-records/", headers=auth_headers)
    row = next(r for r in listed.json()["data"] if r["id"] == body["id"])
    assert row["inflow_level"] is None


@pytest.mark.parametrize("field", ["station_name", "voltage", "operator"])
async def test_patch_required_field_null_400(client, auth_headers, field):
    created = await _create(client, auth_headers)
    resp = await client.patch(
        f"/station-records/{created.json()['id']}",
        json={field: None},
        headers=auth_headers,
    )
    assert resp.status_code == 400


# ---------- 删除 ----------


async def test_delete_normal_user_forbidden(client, auth_headers):
    """普通账号删除本人记录也 403（删除仅超管）"""
    created = await _create(client, auth_headers)
    resp = await client.delete(
        f"/station-records/{created.json()['id']}", headers=auth_headers
    )
    assert resp.status_code == 403


async def test_delete_superadmin_removes_record_and_writes_log(
    client, session, superadmin, superadmin_headers, auth_headers
):
    created = await _create(client, auth_headers)  # 由普通账号创建，超管代为删除
    record_id = created.json()["id"]

    resp = await client.delete(
        f"/station-records/{record_id}", headers=superadmin_headers
    )
    assert resp.status_code == 204
    assert resp.content == b""

    # 记录确实消失（管理端与公开端都查不到）
    admin = await client.get("/station-records/", headers=superadmin_headers)
    assert all(row["id"] != record_id for row in admin.json()["data"])
    public = await client.get("/station-records/public/")
    assert public.json()["total"] == 0

    # 操作日志：object_type=station_record、action=delete_station_record
    logs = (
        await session.exec(
            select(OperationLog).where(
                OperationLog.action == "delete_station_record"
            )
        )
    ).all()
    assert len(logs) == 1
    log = logs[0]
    assert log.object_type == "station_record"
    assert log.object_id == str(record_id)
    assert log.operator_id == superadmin.id
    assert log.operator_name == "超管"


# ---------- R5：当年累计 + 明细日期范围过滤 ----------


async def test_overview_year_run_hours_includes_current_year(
    client, auth_headers
):
    """当年累计含本年度全部记录（含进行中）；不带 year 时按自然年口径"""
    await _create(
        client,
        auth_headers,
        started_at="2020-05-01T08:00:00",
        ended_at="2020-05-01T18:30:00",
    )
    now = datetime.now()
    last_year = now.year - 1
    await _create(
        client,
        auth_headers,
        station_name="大桥泵站",
        started_at=datetime(last_year, 3, 15, 8, 0).isoformat(),
        ended_at=datetime(last_year, 3, 15, 10, 0).isoformat(),
    )
    resp = await client.get("/station-records/public/overview/")
    assert resp.status_code == 200
    zangdun = next(
        item for item in resp.json() if item["station_name"] == "藏墩二站"
    )
    daqiao = next(item for item in resp.json() if item["station_name"] == "大桥泵站")
    # 2020 记录不在当年 → 不计入 year，但计入 total
    assert zangdun["year_run_hours"] == 0
    assert zangdun["total_run_hours"] == 10.5
    # 去年记录：计入 total，不计入本月与当年（不带参数时 year=自然年口径）
    assert daqiao["month_run_hours"] == 0
    assert daqiao["year_run_hours"] == 0
    assert daqiao["total_run_hours"] == 2.0


async def test_overview_year_and_date_range_filters(client, auth_headers):
    """?year= 与 ?start_date=&end_date= 改变 year/month 口径；范围左闭右开、end_date 含当日。"""
    await _create(
        client,
        auth_headers,
        started_at="2026-01-01T08:00:00",
        ended_at="2026-01-01T18:30:00",
    )
    await _create(
        client,
        auth_headers,
        station_name="大桥泵站",
        started_at="2025-06-15T08:00:00",
        ended_at="2025-06-15T10:00:00",
    )

    by_year = await client.get(
        "/station-records/public/overview/", params={"year": 2025}
    )
    assert by_year.status_code == 200
    zangdun = next(
        item for item in by_year.json() if item["station_name"] == "藏墩二站"
    )
    daqiao = next(item for item in by_year.json() if item["station_name"] == "大桥泵站")
    assert zangdun["month_run_hours"] == 0
    assert zangdun["year_run_hours"] == 0
    # month_run_hours 恒为本月口径（不随 year/range 变化）；year_run_hours 按所选范围
    assert daqiao["month_run_hours"] == 0
    assert daqiao["year_run_hours"] == 2.0
    # total_run_hours / record_count / latest_record 保持全量语义不回归
    assert zangdun["total_run_hours"] == 10.5
    assert zangdun["record_count"] == 1

    by_range = await client.get(
        "/station-records/public/overview/",
        params={"start_date": "2026-01-01", "end_date": "2026-01-02"},
    )
    assert by_range.status_code == 200
    row = next(
        item for item in by_range.json() if item["station_name"] == "藏墩二站"
    )
    # month 恒为本月口径；year_run_hours 按所选范围（含 end_date 当日）
    assert row["month_run_hours"] == 0
    assert row["year_run_hours"] == 10.5

    # 单日范围：start=end=01-01 命中 01-01 记录（end_date 含当日）
    inclusive = await client.get(
        "/station-records/public/overview/",
        params={"start_date": "2026-01-01", "end_date": "2026-01-01"},
    )
    row = next(
        item for item in inclusive.json() if item["station_name"] == "藏墩二站"
    )
    assert row["year_run_hours"] == 10.5

    # 范围外：12-31~12-31 不含 01-01 记录
    outside = await client.get(
        "/station-records/public/overview/",
        params={"start_date": "2025-12-31", "end_date": "2025-12-31"},
    )
    row = next(
        item for item in outside.json() if item["station_name"] == "藏墩二站"
    )
    assert row["month_run_hours"] == 0
    assert row["year_run_hours"] == 0


async def test_overview_invalid_date_params_400(client):
    """非法日期 / year+range 同时传 / start>=end → 400 ServiceError"""
    bad_cases = [
        {"year": "abc"},
        {"year": 2025, "start_date": "2026-01-01"},
        {"start_date": "2026-01-02", "end_date": "2026-01-01"},
        {"start_date": "not-a-date"},
    ]
    for params in bad_cases:
        resp = await client.get(
            "/station-records/public/overview/", params=params
        )
        assert resp.status_code == 400, f"{params} → {resp.status_code}"


async def test_public_list_date_range_filter(client, auth_headers):
    """明细 start_date/end_date 按 started_at 过滤，左闭右开；可与既有过滤组合"""
    await _create(
        client,
        auth_headers,
        started_at="2026-01-01T08:00:00",
        ended_at="2026-01-01T18:30:00",
    )
    await _create(
        client,
        auth_headers,
        station_name="大桥泵站",
        started_at="2026-02-01T08:00:00",
        ended_at="2026-02-01T10:00:00",
    )

    spanning = await client.get(
        "/station-records/public/",
        params={"start_date": "2026-01-01", "end_date": "2026-03-01"},
    )
    assert spanning.status_code == 200
    assert spanning.json()["total"] == 2

    jan = await client.get(
        "/station-records/public/",
        params={"start_date": "2026-01-01", "end_date": "2026-01-31"},
    )
    assert jan.json()["total"] == 1
    assert jan.json()["data"][0]["station_name"] == "藏墩二站"

    combined = await client.get(
        "/station-records/public/",
        params={
            "station_name": "大桥泵站",
            "start_date": "2026-02-01",
            "end_date": "2026-02-02",
        },
    )
    assert combined.json()["total"] == 1

    invalid = await client.get(
        "/station-records/public/", params={"start_date": "2026-13-01"}
    )
    assert invalid.status_code == 400


async def test_overview_no_params_defaults_to_current_year(client, auth_headers):
    """F1：无参 overview 的 year_run_hours = 当前自然年累计（与文档口径一致），
    month_run_hours 仍为本月口径。去年记录既不计入 year 也不计入 month；今年非本月记录计入 year 不计入 month。"""
    last_year = datetime.now().year - 1
    await _create(
        client,
        auth_headers,
        started_at=f"{last_year}-06-01T08:00:00",
        ended_at=f"{last_year}-06-01T18:00:00",
    )  # 10h，去年
    this_year_june = datetime.now().replace(month=6, day=1)
    if this_year_june.month == datetime.now().month:
        # 本机月份恰为 6 月时改用 7 月，保证"今年但非本月"样本存在
        this_year_june = this_year_june.replace(month=7)
    await _create(
        client,
        auth_headers,
        station_name="大桥泵站",
        started_at=this_year_june.strftime("%Y-%m-%dT08:00:00"),
        ended_at=this_year_june.strftime("%Y-%m-%dT12:30:00"),
    )  # 4.5h，今年非本月

    resp = await client.get("/station-records/public/overview/")
    assert resp.status_code == 200
    data = resp.json()
    zangdun = next(r for r in data if r["station_name"] == "藏墩二站")
    daqiao = next(r for r in data if r["station_name"] == "大桥泵站")
    # 旧实现（缺省=本月）下这两条断言必红：今年非本月的 4.5h 会计为 0；
    # 去年记录按自然年口径不计入 year（与 test_overview_year_run_hours_includes_current_year 一致）
    assert zangdun["year_run_hours"] == pytest.approx(0.0)
    assert zangdun["month_run_hours"] == pytest.approx(0.0)
    assert daqiao["year_run_hours"] == pytest.approx(4.5)
    assert daqiao["month_run_hours"] == pytest.approx(0.0)
