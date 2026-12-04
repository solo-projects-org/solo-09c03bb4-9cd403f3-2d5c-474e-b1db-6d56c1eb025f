"""接口级测试：报送、换报、成环退回、查位（每个用例独立临时库）。"""
import os
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch):
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    monkeypatch.setenv("COREBOX_DB", tmp.name)
    # 重新加载模块使 DB_PATH 指向临时库
    import importlib
    import app.database as database
    import app.main as main
    importlib.reload(database)
    importlib.reload(main)
    main.init_db()
    with TestClient(main.app) as c:
        yield c
    os.unlink(tmp.name)


def _post(client, bh, mn, boxes):
    return client.post(
        f"/boreholes/{bh}/manifests/{mn}",
        json={"manifest_no": mn, "box_nos": boxes},
    )


def _put(client, bh, mn, boxes):
    return client.put(
        f"/boreholes/{bh}/manifests/{mn}",
        json={"manifest_no": mn, "box_nos": boxes},
    )


def test_submit_dedup_and_position_chain(client):
    r = _post(client, "ZK01", "M1", ["A", "B", "B", "C"])
    assert r.status_code == 201
    body = r.json()
    assert body["box_count_submitted"] == 4
    assert body["box_count_deduped"] == 3
    assert body["duplicate_boxes"] == ["B"]

    r = client.get("/boreholes/ZK01/boxes/B/position")
    assert r.status_code == 200
    p = r.json()
    assert p["earliest_position"] == 2 and p["latest_position"] == 2
    assert p["catalogable"] is True
    assert p["note"] == "排位唯一，可补录"


def test_cross_manifest_partial_order(client):
    # M1: A B C；M2: B D → A→B→C 与 B→D，C/D 排位不唯一
    assert _post(client, "ZK02", "M1", ["A", "B", "C"]).status_code == 201
    assert _post(client, "ZK02", "M2", ["B", "D"]).status_code == 201

    r = client.get("/boreholes/ZK02/boxes").json()
    assert r["total_boxes"] == 4
    by = {b["box_no"]: b for b in r["boxes"]}
    assert by["A"]["catalogable"] and by["B"]["catalogable"]
    assert (by["C"]["earliest_position"], by["C"]["latest_position"]) == (3, 4)
    assert (by["D"]["earliest_position"], by["D"]["latest_position"]) == (3, 4)
    assert not by["C"]["catalogable"] and not by["D"]["catalogable"]

    pos = client.get("/boreholes/ZK02/boxes/A/position").json()
    assert pos["earliest_position"] == pos["latest_position"] == 1


def test_cycle_rejected_and_state_unchanged(client):
    assert _post(client, "ZK03", "M1", ["A", "B"]).status_code == 201
    assert _post(client, "ZK03", "M2", ["B", "C"]).status_code == 201

    # 换报 M2 为 [B,C,A]，新增 B→C、C→A，与 M1 的 A→B 合成环 A→B→C→A
    r = _put(client, "ZK03", "M2", ["B", "C", "A"])
    assert r.status_code == 409
    err = r.json()
    assert err["error"] == "cyclic_order"
    assert set(err["cycle"]) == {"A", "B", "C"}
    prov = {(e["from_box"], e["to_box"]): e["manifests"]
            for e in err["cycle_provenance"]}
    assert prov[("A", "B")] == ["M1"]
    assert prov[("B", "C")] == ["M2"]
    assert prov[("C", "A")] == ["M2"]

    # 旧状态不变：M2 仍是 B→C，查位结果照旧
    mans = client.get("/boreholes/ZK03/manifests").json()
    m2 = next(m for m in mans if m["manifest_no"] == "M2")
    assert m2["box_nos"] == ["B", "C"]
    pos = client.get("/boreholes/ZK03/boxes/C/position").json()
    assert pos["earliest_position"] == pos["latest_position"] == 3


def test_replace_manifest_ok(client):
    assert _post(client, "ZK04", "M1", ["A", "B", "C"]).status_code == 201
    r = _put(client, "ZK04", "M1", ["A", "X", "C"])
    assert r.status_code == 200
    assert r.json()["action"] == "replaced"
    boxes = client.get("/boreholes/ZK04/boxes").json()
    assert {b["box_no"] for b in boxes["boxes"]} == {"A", "X", "C"}
    assert client.get("/boreholes/ZK04/boxes/B/position").status_code == 404


def test_duplicate_post_conflicts(client):
    _post(client, "ZK05", "M1", ["A"])
    r = _post(client, "ZK05", "M1", ["A", "B"])
    assert r.status_code == 409


def test_unknown_box_404(client):
    _post(client, "ZK06", "M1", ["A"])
    r = client.get("/boreholes/ZK06/boxes/Z/position")
    assert r.status_code == 404


def test_manifest_no_mismatch(client):
    r = client.post(
        "/boreholes/ZK07/manifests/M1",
        json={"manifest_no": "M9", "box_nos": ["A"]},
    )
    assert r.status_code == 422


def test_empty_payload_rejected(client):
    r = client.post(
        "/boreholes/ZK08/manifests/M1",
        json={"manifest_no": "M1", "box_nos": []},
    )
    assert r.status_code == 422


def test_single_box_manifest(client):
    assert _post(client, "ZK09", "M1", ["SOLO"]).status_code == 201
    p = client.get("/boreholes/ZK09/boxes/SOLO/position").json()
    assert p["earliest_position"] == p["latest_position"] == 1
    assert p["catalogable"] is True
