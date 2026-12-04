"""接口级测试：测长单报送/更正、缺档箱、整单不可分摊与采取率区间。"""
import os
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch):
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    monkeypatch.setenv("COREBOX_DB", tmp.name)
    import importlib
    import app.database as database
    import app.main as main
    importlib.reload(database)
    importlib.reload(main)
    main.init_db()
    with TestClient(main.app) as c:
        yield c
    os.unlink(tmp.name)


def _sheet(runs, boxes):
    return {"runs": runs, "boxes": boxes}


def _put_manifest(client, bh, mn, boxes):
    return client.put(
        f"/boreholes/{bh}/manifests/{mn}",
        json={"manifest_no": mn, "box_nos": boxes},
    )


def _put_sheet(client, bh, runs, boxes):
    return client.put(
        f"/boreholes/{bh}/length-sheet", json=_sheet(runs, boxes)
    )


# ----------------------------- 报送与校验 -----------------------------

def test_sheet_create_and_replace(client):
    payload_runs = [{"run_no": "R1", "footage_cm": 100}]
    payload_boxes = [
        {"box_no": "B1", "measured_cm": 40, "candidate_runs": ["R1"]}
    ]
    r = _put_sheet(client, "ZK01", payload_runs, payload_boxes)
    assert r.status_code == 200
    body = r.json()
    assert body["action"] == "created"
    assert body["run_count"] == 1 and body["box_count"] == 1
    assert body["total_footage_cm"] == 100 and body["total_measured_cm"] == 40

    r2 = _put_sheet(
        client, "ZK01",
        [{"run_no": "R1", "footage_cm": 200}, {"run_no": "R2", "footage_cm": 150}],
        [{"box_no": "B1", "measured_cm": 90, "candidate_runs": ["R1", "R2"]}],
    )
    assert r2.status_code == 200
    assert r2.json()["action"] == "replaced"

    got = client.get("/boreholes/ZK01/length-sheet").json()
    assert {r["run_no"]: r["footage_cm"] for r in got["runs"]} == {
        "R1": 200, "R2": 150
    }
    assert got["boxes"][0]["candidate_runs"] == ["R1", "R2"]


@pytest.mark.parametrize(
    "runs,boxes",
    [
        # 进尺非正
        ([{"run_no": "R1", "footage_cm": 0}],
         [{"box_no": "B1", "measured_cm": 0, "candidate_runs": ["R1"]}]),
        # 实测长度为负
        ([{"run_no": "R1", "footage_cm": 100}],
         [{"box_no": "B1", "measured_cm": -1, "candidate_runs": ["R1"]}]),
        # 小数不接受（长度用整数厘米）
        ([{"run_no": "R1", "footage_cm": 100}],
         [{"box_no": "B1", "measured_cm": 1.5, "candidate_runs": ["R1"]}]),
        # 候选回次为空
        ([{"run_no": "R1", "footage_cm": 100}],
         [{"box_no": "B1", "measured_cm": 10, "candidate_runs": []}]),
        # 候选回次未登记
        ([{"run_no": "R1", "footage_cm": 100}],
         [{"box_no": "B1", "measured_cm": 10, "candidate_runs": ["RX"]}]),
        # 回次号重复
        ([{"run_no": "R1", "footage_cm": 100},
          {"run_no": "R1", "footage_cm": 200}],
         [{"box_no": "B1", "measured_cm": 10, "candidate_runs": ["R1"]}]),
        # 箱号重复
        ([{"run_no": "R1", "footage_cm": 100}],
         [{"box_no": "B1", "measured_cm": 10, "candidate_runs": ["R1"]},
          {"box_no": "B1", "measured_cm": 20, "candidate_runs": ["R1"]}]),
        # 空回次清单 / 空箱清单
        ([], [{"box_no": "B1", "measured_cm": 10, "candidate_runs": ["R1"]}]),
        ([{"run_no": "R1", "footage_cm": 100}], []),
    ],
)
def test_invalid_sheet_rejected_422(client, runs, boxes):
    r = _put_sheet(client, "ZK-BAD", runs, boxes)
    assert r.status_code == 422


def test_duplicate_candidate_runs_deduped(client):
    r = _put_sheet(
        client, "ZK-DUP",
        [{"run_no": "R1", "footage_cm": 100}],
        [{"box_no": "B1", "measured_cm": 10, "candidate_runs": ["R1", "R1", " R1 "]}],
    )
    assert r.status_code == 200
    got = client.get("/boreholes/ZK-DUP/length-sheet").json()
    assert got["boxes"][0]["candidate_runs"] == ["R1"]


# ----------------------------- 采取率查询 -----------------------------

def _setup_zk02(client):
    # 现行清单：B1、B2、B3 均在档
    _put_manifest(client, "ZK02", "M1", ["B1", "B2", "B3"])
    _put_sheet(
        client, "ZK02",
        [{"run_no": r, "footage_cm": 100} for r in ("R1", "R2", "R3")],
        [
            {"box_no": "B1", "measured_cm": 60, "candidate_runs": ["R1", "R2"]},
            {"box_no": "B2", "measured_cm": 60, "candidate_runs": ["R2", "R3"]},
            {"box_no": "B3", "measured_cm": 80,
             "candidate_runs": ["R1", "R2", "R3"]},
        ],
    )


def test_recovery_ranges_ok(client):
    _setup_zk02(client)
    r = client.get("/boreholes/ZK02/runs/R2/recovery")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    rec = body["recovery"]
    assert rec["footage_cm"] == 100
    assert (rec["min_core_cm"], rec["max_core_cm"]) == (0, 100)
    assert rec["min_recovery_rate"] == 0.0
    assert rec["max_recovery_rate"] == 1.0

    r1 = client.get("/boreholes/ZK02/runs/R1/recovery").json()["recovery"]
    assert (r1["min_core_cm"], r1["max_core_cm"]) == (0, 100)
    assert (r1["min_recovery_rate"], r1["max_recovery_rate"]) == (0.0, 1.0)


def test_missing_boxes_listed_and_no_rates(client):
    # 现行清单只有 B1、B2；测长单多了 B3 → B3 缺档
    _put_manifest(client, "ZK03", "M1", ["B1", "B2"])
    _put_sheet(
        client, "ZK03",
        [{"run_no": "R1", "footage_cm": 100}],
        [
            {"box_no": "B1", "measured_cm": 30, "candidate_runs": ["R1"]},
            {"box_no": "B2", "measured_cm": 30, "candidate_runs": ["R1"]},
            {"box_no": "B3", "measured_cm": 30, "candidate_runs": ["R1"]},
        ],
    )
    r = client.get("/boreholes/ZK03/runs/R1/recovery")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "missing_boxes"
    assert body["missing_boxes"] == ["B3"]
    assert body["recovery"] is None
    # 测长单保留
    assert client.get("/boreholes/ZK03/length-sheet").status_code == 200


def test_infeasible_sheet_reports_length_mismatch(client):
    _put_manifest(client, "ZK04", "M1", ["B1", "B2"])
    _put_sheet(
        client, "ZK04",
        [{"run_no": "R1", "footage_cm": 10}, {"run_no": "R2", "footage_cm": 10}],
        [
            {"box_no": "B1", "measured_cm": 15, "candidate_runs": ["R1"]},
            {"box_no": "B2", "measured_cm": 5, "candidate_runs": ["R2"]},
        ],
    )
    r = client.get("/boreholes/ZK04/runs/R1/recovery")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "infeasible"
    assert body["recovery"] is None
    assert body["missing_boxes"] is None
    assert client.get("/boreholes/ZK04/length-sheet").status_code == 200


def test_missing_box_takes_precedence_over_infeasibility(client):
    # 既缺档又对不上时，先报缺档（箱号都齐了才谈分摊）
    _put_manifest(client, "ZK05", "M1", ["B1"])
    _put_sheet(
        client, "ZK05",
        [{"run_no": "R1", "footage_cm": 10}],
        [
            {"box_no": "B1", "measured_cm": 30, "candidate_runs": ["R1"]},
            {"box_no": "B2", "measured_cm": 30, "candidate_runs": ["R1"]},
        ],
    )
    body = client.get("/boreholes/ZK05/runs/R1/recovery").json()
    assert body["status"] == "missing_boxes"
    assert body["missing_boxes"] == ["B2"]


def test_unknown_run_and_missing_sheet_404(client):
    _setup_zk02(client)
    r = client.get("/boreholes/ZK02/runs/NOPE/recovery")
    assert r.status_code == 404
    assert r.json()["error"] == "not_found"

    r = client.get("/boreholes/ZK-EMPTY/runs/R1/recovery")
    assert r.status_code == 404


def test_sheet_kept_when_correction_fails(client):
    import sqlite3

    from app.database import get_conn
    _setup_zk02(client)
    original = client.get("/boreholes/ZK02/length-sheet").json()

    class FailingConn(sqlite3.Connection):
        """仅在写入新回次行时失败，触发事务回滚。"""

        def executemany(self, sql, params):
            if "INSERT INTO length_sheet_runs" in sql:
                raise sqlite3.OperationalError("injected failure for test")
            return super().executemany(sql, params)

    # 让应用用同一个临时库路径；关闭 TestClient 的服务端异常重抛，以收到 500 响应
    import app.database as database
    import app.main as main
    db_path = str(database.DB_PATH)

    def failing_get_conn():
        conn = sqlite3.connect(
            db_path, timeout=30, isolation_level=None,
            factory=FailingConn, check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
        finally:
            conn.close()

    with TestClient(main.app, raise_server_exceptions=False) as failing_client:
        failing_client.app.dependency_overrides[get_conn] = failing_get_conn
        r = failing_client.put(
            "/boreholes/ZK02/length-sheet",
            json=_sheet(
                [{"run_no": "X1", "footage_cm": 1}],
                [{"box_no": "B1", "measured_cm": 1, "candidate_runs": ["X1"]}],
            ),
        )
        assert r.status_code == 500
        assert r.json()["error"] == "internal_error"

    # 原单保持不变
    kept = client.get("/boreholes/ZK02/length-sheet").json()
    assert kept["run_count"] == original["run_count"]
    assert [r["run_no"] for r in kept["runs"]] == ["R1", "R2", "R3"]
    # 原单查询照旧供数
    body = client.get("/boreholes/ZK02/runs/R2/recovery").json()
    assert body["status"] == "ok"
    assert body["recovery"]["min_core_cm"] == 0


def test_resubmit_after_manifest_change_flips_missing_to_ok(client):
    # “换报后缺档”：先齐档供数，清单换报丢掉 B3 → 缺档，补回后恢复
    _setup_zk02(client)
    assert client.get("/boreholes/ZK02/runs/R1/recovery").json()["status"] == "ok"

    _put_manifest(client, "ZK02", "M1", ["B1", "B2"])
    body = client.get("/boreholes/ZK02/runs/R1/recovery").json()
    assert body["status"] == "missing_boxes"
    assert body["missing_boxes"] == ["B3"]

    _put_manifest(client, "ZK02", "M1", ["B1", "B2", "B3"])
    assert client.get("/boreholes/ZK02/runs/R1/recovery").json()["status"] == "ok"


def test_sheet_boxes_not_required_to_cover_every_current_box(client):
    # 现行清单有 B1、B2，测长单只测了 B1：不算缺档，B2 不参与分摊
    _put_manifest(client, "ZK06", "M1", ["B1", "B2"])
    _put_sheet(
        client, "ZK06",
        [{"run_no": "R1", "footage_cm": 100}],
        [{"box_no": "B1", "measured_cm": 40, "candidate_runs": ["R1"]}],
    )
    body = client.get("/boreholes/ZK06/runs/R1/recovery").json()
    assert body["status"] == "ok"
    assert body["recovery"]["min_core_cm"] == body["recovery"]["max_core_cm"] == 40
    assert body["recovery"]["min_recovery_rate"] == 0.4
