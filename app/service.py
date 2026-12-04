"""业务服务层：清单报送/换报（事务化）与基于现行状态的查位。"""
from __future__ import annotations

import sqlite3
from typing import List, Tuple

from . import graph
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
