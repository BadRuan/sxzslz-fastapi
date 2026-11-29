"""积分规则接口：公开可读，数值与计分常量一致"""


async def test_rules_public(client):
    """不带头即可读取；行为分、里程碑、等级、质量系数四块齐全且与常量一致"""
    resp = await client.get("/points/rules")  # 不带头，公开
    assert resp.status_code == 200
    body = resp.json()
    behaviors = {b["action"]: b for b in body["behaviors"]}
    assert behaviors["publish"]["points"] == 10
    assert behaviors["receive_like"]["daily_cap"] == 200
    assert behaviors["receive_view"]["daily_cap"] == 100
    assert behaviors["upload_document"]["points"] == 3
    assert [m["threshold"] for m in body["milestones"]["view"]] == [50, 200, 500, 1000]
    assert [l["threshold"] for l in body["levels"]] == [0, 100, 500, 2000, 5000, 10000]
    assert body["quality"]["max"] == 2.0
