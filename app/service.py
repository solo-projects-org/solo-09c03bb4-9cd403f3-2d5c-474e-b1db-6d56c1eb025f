"""业务服务层：清单报送/换报（事务化）与基于现行状态的查位。"""
from __future__ import annotations

import sqlite3
from typing import List, Tuple

from . import allocation, graph
from .graph import CyclicError


class NotFoundError(Exception):
    pass


class ConflictError(Exception):
    pass


# ----------------------------- 报送 / 换报 -----------------------------

def submit_manifest(
    conn: sqlite3.Connection,
    borehole_id: str,
    manifest_no: str,
    raw_box_nos: List[str],
    *,
    allow_replace: bool,
) -> dict:
    """在单事务内接收或整份换报一份清单。

    成环（或其它错误）时回滚，调用方拿到的仍是旧的已提交状态。
    """
    boxes = graph.dedup_keep_order(raw_box_nos)
    duplicates = [b for i, b in enumerate(raw_box_nos) if b in raw_box_nos[:i]]

    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            "SELECT id FROM manifests WHERE borehole_id=? AND manifest_no=?",
            (borehole_id, manifest_no),
        ).fetchone()
        if existing is not None and not allow_replace:
            raise ConflictError(
                f"清单 {manifest_no} 已存在；整份换报请使用 PUT"
            )
        action = "replaced" if existing is not None else "created"

        # 1. 取出现行所有边（含来源清单），剔除被换报清单的旧边
        rows = conn.execute(
            "SELECT src_box, dst_box, manifest_no FROM current_relations "
            "WHERE borehole_id=?",
            (borehole_id,),
        ).fetchall()
        edge_manifests: dict[Tuple[str, str], List[str]] = {}
        for r in rows:
            if r["manifest_no"] == manifest_no:
                continue
            edge_manifests.setdefault((r["src_box"], r["dst_box"]), []).append(
                r["manifest_no"]
            )

        # 2. 叠加本次清单的相邻边
        for a, b in zip(boxes, boxes[1:]):
            edge_manifests.setdefault((a, b), [])
            if manifest_no not in edge_manifests[(a, b)]:
                edge_manifests[(a, b)].append(manifest_no)

        # 3. 成环检测：环上箱号 + 每条关系出自哪份清单
        adj = graph.build_adjacency(list(edge_manifests.keys()))
        cyc = graph.find_cycle(adj, edge_manifests)
        if cyc is not None:
            cycle_nodes, provenance = cyc
            raise CyclicError(cycle_nodes, provenance)

        # 4. 落库（仍在同一事务内）
        if existing is not None:
            manifest_id = existing["id"]
            conn.execute(
                "DELETE FROM manifest_entries WHERE manifest_id=?", (manifest_id,)
            )
            conn.execute(
                "DELETE FROM current_relations "
                "WHERE borehole_id=? AND manifest_no=?",
                (borehole_id, manifest_no),
            )
        else:
            cur = conn.execute(
                "INSERT INTO manifests(borehole_id, manifest_no, box_count) "
                "VALUES (?, ?, ?)",
                (borehole_id, manifest_no, len(boxes)),
            )
            manifest_id = cur.lastrowid

        if existing is not None:
            conn.execute(
                "UPDATE manifests SET box_count=?, "
                "updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
                (len(boxes), manifest_id),
            )

        conn.executemany(
            "INSERT INTO manifest_entries(manifest_id, seq, box_no) VALUES (?, ?, ?)",
            [(manifest_id, i, b) for i, b in enumerate(boxes, start=1)],
        )

        # 重建该孔的现行箱子集合与边集合
        conn.execute(
            "DELETE FROM current_boxes WHERE borehole_id=?", (borehole_id,)
        )
        conn.execute(
            "DELETE FROM current_relations WHERE borehole_id=?", (borehole_id,)
        )
        all_boxes: set[str] = set()
        edge_rows = []
        for (src, dst), mans in edge_manifests.items():
            all_boxes.add(src)
            all_boxes.add(dst)
            for m in mans:
                edge_rows.append((borehole_id, src, dst, m))
        # 孤立箱（只出现在单箱清单里）也要进现行箱子集合
        all_boxes.update(boxes)
        conn.executemany(
            "INSERT INTO current_boxes(borehole_id, box_no) VALUES (?, ?)",
            [(borehole_id, b) for b in sorted(all_boxes)],
        )
        conn.executemany(
            "INSERT INTO current_relations"
            "(borehole_id, src_box, dst_box, manifest_no) VALUES (?, ?, ?, ?)",
            edge_rows,
        )

        current_manifests = [
            r["manifest_no"]
            for r in conn.execute(
                "SELECT manifest_no FROM manifests WHERE borehole_id=? "
                "ORDER BY manifest_no",
                (borehole_id,),
            ).fetchall()
        ]
        current_boxes = [
            r["box_no"]
            for r in conn.execute(
                "SELECT box_no FROM current_boxes WHERE borehole_id=? ORDER BY box_no",
                (borehole_id,),
            ).fetchall()
        ]
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "borehole_id": borehole_id,
        "manifest_no": manifest_no,
        "action": action,
        "box_count_submitted": len(raw_box_nos),
        "box_count_deduped": len(boxes),
        "duplicate_boxes": graph.dedup_keep_order(duplicates),
        "current_manifests": current_manifests,
        "current_boxes": current_boxes,
    }


# ------------------------------- 查位 -------------------------------

def _load_current_graph(
    conn: sqlite3.Connection, borehole_id: str
) -> Tuple[List[str], dict[str, List[str]]]:
    """只读现行状态表（同一连接=同一已提交快照），不读 manifest_entries。"""
    nodes = [
        r["box_no"]
        for r in conn.execute(
            "SELECT box_no FROM current_boxes WHERE borehole_id=? ORDER BY box_no",
            (borehole_id,),
        ).fetchall()
    ]
    edges = [
        (r["src_box"], r["dst_box"])
        for r in conn.execute(
            "SELECT src_box, dst_box FROM current_relations "
            "WHERE borehole_id=?",
            (borehole_id,),
        ).fetchall()
    ]
    adj = graph.build_adjacency(edges)
    for n in nodes:
        adj.setdefault(n, [])
    return nodes, adj


def get_position(
    conn: sqlite3.Connection, borehole_id: str, box_no: str
) -> dict:
    nodes, adj = _load_current_graph(conn, borehole_id)
    if box_no not in nodes:
        raise NotFoundError(
            f"钻孔 {borehole_id} 的现行清单中没有箱子 {box_no}"
        )
    positions = graph.compute_positions(nodes, adj)
    p = positions[box_no]
    note = (
        "排位唯一，可补录"
        if p["catalogable"]
        else "排位不唯一，暂不可补录"
    )
    return {
        "borehole_id": borehole_id,
        "box_no": box_no,
        "total_boxes": len(nodes),
        "earliest_position": p["earliest_position"],
        "latest_position": p["latest_position"],
        "reachable": p["reachable"],
        "catalogable": p["catalogable"],
        "note": note,
    }


def list_boxes(conn: sqlite3.Connection, borehole_id: str) -> dict:
    nodes, adj = _load_current_graph(conn, borehole_id)
    positions = graph.compute_positions(nodes, adj)
    boxes = sorted(
        (
            {
                "box_no": b,
                "earliest_position": positions[b]["earliest_position"],
                "latest_position": positions[b]["latest_position"],
                "catalogable": positions[b]["catalogable"],
            }
            for b in nodes
        ),
        key=lambda x: (x["earliest_position"], x["box_no"]),
    )
    return {"borehole_id": borehole_id, "total_boxes": len(nodes), "boxes": boxes}


def list_manifests(conn: sqlite3.Connection, borehole_id: str) -> List[dict]:
    mrows = conn.execute(
        "SELECT id, manifest_no, box_count, updated_at FROM manifests "
        "WHERE borehole_id=? ORDER BY manifest_no",
        (borehole_id,),
    ).fetchall()
    out = []
    for m in mrows:
        entries = [
            r["box_no"]
            for r in conn.execute(
                "SELECT box_no FROM manifest_entries WHERE manifest_id=? "
                "ORDER BY seq",
                (m["id"],),
            ).fetchall()
        ]
        out.append(
            {
                "manifest_no": m["manifest_no"],
                "box_count": m["box_count"],
                "box_nos": entries,
                "updated_at": m["updated_at"],
            }
        )
    return out


# ----------------------------- 测长单 -----------------------------

def submit_length_sheet(
    conn: sqlite3.Connection, borehole_id: str, payload
) -> dict:
    """整份报送/更正该孔的测长单（每孔至多一份），单事务替换。

    报送时只做单据自身的结构与取值校验（已由 Pydantic 完成）；
    缺档箱核对与整单可行性在查询时对照现行清单判定，单据一律留档。
    更正失败（事务内任何异常）整体回滚，原单保持不变。
    """
    runs = [(r.run_no, r.footage_cm) for r in payload.runs]
    boxes = [
        (b.box_no, b.measured_cm, list(b.candidate_runs)) for b in payload.boxes
    ]
    total_footage = sum(f for _, f in runs)
    total_measured = sum(m for _, m, _ in boxes)

    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            "SELECT id FROM length_sheets WHERE borehole_id=?", (borehole_id,)
        ).fetchone()
        action = "replaced" if existing is not None else "created"
        if existing is not None:
            sheet_id = existing["id"]
            # 级联删除 runs/boxes/box_runs（foreign_keys=ON）
            conn.execute("DELETE FROM length_sheets WHERE id=?", (sheet_id,))
        cur = conn.execute(
            "INSERT INTO length_sheets(borehole_id, run_count, box_count) "
            "VALUES (?, ?, ?)",
            (borehole_id, len(runs), len(boxes)),
        )
        sheet_id = cur.lastrowid

        conn.executemany(
            "INSERT INTO length_sheet_runs(sheet_id, run_no, footage_cm) "
            "VALUES (?, ?, ?)",
            [(sheet_id, rno, footage) for rno, footage in runs],
        )
        for box_no, measured, cand_runs in boxes:
            brow = conn.execute(
                "INSERT INTO length_sheet_boxes"
                "(sheet_id, box_no, measured_cm) VALUES (?, ?, ?)",
                (sheet_id, box_no, measured),
            )
            box_row_id = brow.lastrowid
            conn.executemany(
                "INSERT INTO length_sheet_box_runs(box_row_id, run_no) "
                "VALUES (?, ?)",
                [(box_row_id, rno) for rno in cand_runs],
            )

        row = conn.execute(
            "SELECT updated_at FROM length_sheets WHERE id=?", (sheet_id,)
        ).fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "borehole_id": borehole_id,
        "action": action,
        "run_count": len(runs),
        "box_count": len(boxes),
        "total_footage_cm": total_footage,
        "total_measured_cm": total_measured,
        "runs": [r.model_dump() for r in payload.runs],
        "boxes": [b.model_dump() for b in payload.boxes],
        "updated_at": row["updated_at"],
    }


def get_length_sheet(conn: sqlite3.Connection, borehole_id: str) -> dict:
    """读取该孔已提交的测长单（留档查看）；无单 → 404。"""
    sheet = conn.execute(
        "SELECT id, run_count, box_count, updated_at FROM length_sheets "
        "WHERE borehole_id=?",
        (borehole_id,),
    ).fetchone()
    if sheet is None:
        raise NotFoundError(f"钻孔 {borehole_id} 还没有已提交的测长单")
    runs = [
        {"run_no": r["run_no"], "footage_cm": r["footage_cm"]}
        for r in conn.execute(
            "SELECT run_no, footage_cm FROM length_sheet_runs "
            "WHERE sheet_id=? ORDER BY id",
            (sheet["id"],),
        ).fetchall()
    ]
    boxes = []
    for b in conn.execute(
        "SELECT id, box_no, measured_cm FROM length_sheet_boxes "
        "WHERE sheet_id=? ORDER BY id",
        (sheet["id"],),
    ).fetchall():
        cand = [
            r["run_no"]
            for r in conn.execute(
                "SELECT run_no FROM length_sheet_box_runs WHERE box_row_id=? "
                "ORDER BY id",
                (b["id"],),
            ).fetchall()
        ]
        boxes.append(
            {
                "box_no": b["box_no"],
                "measured_cm": b["measured_cm"],
                "candidate_runs": cand,
            }
        )
    return {
        "borehole_id": borehole_id,
        "run_count": sheet["run_count"],
        "box_count": sheet["box_count"],
        "runs": runs,
        "boxes": boxes,
        "updated_at": sheet["updated_at"],
    }


def _load_sheet_payload(
    conn: sqlite3.Connection, borehole_id: str
) -> Tuple[list, dict, list, dict, dict]:
    """在同一连接内读已提交测长单，返回流网络所需的五个结构。

    无单时抛 NotFoundError。
    """
    sheet = conn.execute(
        "SELECT id FROM length_sheets WHERE borehole_id=?", (borehole_id,)
    ).fetchone()
    if sheet is None:
        raise NotFoundError(f"钻孔 {borehole_id} 还没有已提交的测长单")
    sheet_id = sheet["id"]

    run_rows = conn.execute(
        "SELECT run_no, footage_cm FROM length_sheet_runs WHERE sheet_id=? "
        "ORDER BY id",
        (sheet_id,),
    ).fetchall()
    runs = [r["run_no"] for r in run_rows]
    footage = {r["run_no"]: r["footage_cm"] for r in run_rows}

    box_rows = conn.execute(
        "SELECT id, box_no, measured_cm FROM length_sheet_boxes "
        "WHERE sheet_id=? ORDER BY id",
        (sheet_id,),
    ).fetchall()
    boxes = [b["box_no"] for b in box_rows]
    measured = {b["box_no"]: b["measured_cm"] for b in box_rows}
    candidates: dict[str, list[str]] = {}
    for b in box_rows:
        cand = [
            r["run_no"]
            for r in conn.execute(
                "SELECT run_no FROM length_sheet_box_runs WHERE box_row_id=? "
                "ORDER BY id",
                (b["id"],),
            ).fetchall()
        ]
        candidates[b["box_no"]] = cand
    return runs, footage, boxes, measured, candidates


def get_recovery(
    conn: sqlite3.Connection, borehole_id: str, run_no: str
) -> dict:
    """查某回次在整单所有可行分摊中的最短/最长岩芯长度与采取率。

    全程使用同一连接并包在单个只读事务里（钉住同一个 WAL 已提交快照），
    测长单与现行清单一定来自同一已提交状态。
    - 有箱未见于该孔任何现行清单 → status=missing_boxes，列出缺档箱号，不出采取率；
    - 箱号齐全但整单无法分摊 → status=infeasible，不出采取率；
    - 两种情况测长单均保留。无测长单或回次未登记 → 404。
    """
    conn.execute("BEGIN")
    try:
        runs, footage, boxes, measured, candidates = _load_sheet_payload(
            conn, borehole_id
        )
        if run_no not in footage:
            raise NotFoundError(
                f"钻孔 {borehole_id} 的测长单中没有回次 {run_no}"
            )

        # 现行清单中的箱子集合（同一已提交状态）
        current_boxes = {
            r["box_no"]
            for r in conn.execute(
                "SELECT box_no FROM current_boxes WHERE borehole_id=?",
                (borehole_id,),
            ).fetchall()
        }
    finally:
        # 只读事务：无论正常结束还是抛 404 都释放快照
        conn.execute("COMMIT")
    missing = sorted(b for b in boxes if b not in current_boxes)
    if missing:
        return {
            "borehole_id": borehole_id,
            "run_no": run_no,
            "status": "missing_boxes",
            "recovery": None,
            "missing_boxes": missing,
            "message": (
                "测长单上有箱子未见于该孔任何现行清单，缺档箱号见 "
                "missing_boxes；测长单已保留，本次不出采取率"
            ),
        }

    if not allocation.feasible_allocation(
        runs, footage, boxes, measured, candidates
    ):
        return {
            "borehole_id": borehole_id,
            "run_no": run_no,
            "status": "infeasible",
            "recovery": None,
            "missing_boxes": None,
            "message": (
                "箱号齐全但整单无法分摊：各箱实测长度无法在可能所属回次内全部分完"
                "且不超过各回次进尺（长度对不上）；测长单已保留，本次不出采取率"
            ),
        }

    shortest, longest = allocation.run_length_bounds(
        runs, footage, boxes, measured, candidates, run_no
    )
    denom = footage[run_no]
    recovery = {
        "run_no": run_no,
        "footage_cm": denom,
        "min_core_cm": shortest,
        "max_core_cm": longest,
        "min_recovery_rate": round(shortest / denom, 6),
        "max_recovery_rate": round(longest / denom, 6),
    }
    return {
        "borehole_id": borehole_id,
        "run_no": run_no,
        "status": "ok",
        "recovery": recovery,
        "missing_boxes": None,
        "message": "整单可分摊，区间为所有可行分摊中该回次实际可达的最短/最长值",
    }
