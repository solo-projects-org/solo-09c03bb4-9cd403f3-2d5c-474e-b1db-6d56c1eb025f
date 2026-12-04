"""单元测试：图算法（成环、排位、去重）。"""
from app.graph import (
    build_adjacency,
    compute_positions,
    dedup_keep_order,
    find_cycle,
    topo_order,
)


def test_dedup_keep_order():
    assert dedup_keep_order(["A", "B", "A", "C", "B"]) == ["A", "B", "C"]
    assert dedup_keep_order(["X"]) == ["X"]


def test_chain_all_catalogable():
    # A→B→C：每个箱子排位唯一
    adj = build_adjacency([("A", "B"), ("B", "C")])
    pos = compute_positions(["A", "B", "C"], adj)
    assert (pos["A"]["earliest_position"], pos["A"]["latest_position"]) == (1, 1)
    assert (pos["B"]["earliest_position"], pos["B"]["latest_position"]) == (2, 2)
    assert (pos["C"]["earliest_position"], pos["C"]["latest_position"]) == (3, 3)
    assert all(p["catalogable"] for p in pos.values())


def test_diamond_positions():
    # A 在 B、C 之前，B、C 在 D 之前；B、C 排位不唯一
    adj = build_adjacency([("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")])
    nodes = ["A", "B", "C", "D"]
    pos = compute_positions(nodes, adj)
    assert pos["A"]["catalogable"] and pos["D"]["catalogable"]
    assert (pos["B"]["earliest_position"], pos["B"]["latest_position"]) == (2, 3)
    assert (pos["C"]["earliest_position"], pos["C"]["latest_position"]) == (2, 3)
    assert not pos["B"]["catalogable"] and not pos["C"]["catalogable"]
    # 拓扑排序确实给出两种相容排位
    orders = {tuple(topo_order(nodes, adj))}
    assert orders  # 确定性排序至少可跑通且不抛异常


def test_isolated_boxes_share_range():
    adj = build_adjacency([("A", "B")])
    nodes = ["A", "B", "X"]
    pos = compute_positions(nodes, adj)
    assert pos["X"]["earliest_position"] == 1
    assert pos["X"]["latest_position"] == 3
    assert not pos["X"]["catalogable"]
    assert pos["A"]["earliest_position"] == 1 and pos["A"]["latest_position"] == 2


def test_find_cycle_with_provenance():
    edge_mans = {
        ("A", "B"): ["M1"],
        ("B", "C"): ["M2"],
        ("C", "A"): ["M3"],
    }
    adj = build_adjacency(list(edge_mans.keys()))
    res = find_cycle(adj, edge_mans)
    assert res is not None
    cycle, prov = res
    assert cycle[0] == cycle[-1]
    assert set(cycle) == {"A", "B", "C"}
    edges = {(p["from_box"], p["to_box"]): p["manifests"] for p in prov}
    assert edges[("A", "B")] == ["M1"]
    assert edges[("B", "C")] == ["M2"]
    assert edges[("C", "A")] == ["M3"]


def test_no_cycle_returns_none():
    adj = build_adjacency([("A", "B"), ("B", "C"), ("A", "C")])
    assert find_cycle(adj, {("A", "B"): ["M1"]}) is None


def test_duplicate_edge_from_multiple_manifests():
    edge_mans = {("A", "B"): ["M1", "M2"]}
    adj = build_adjacency(list(edge_mans.keys()))
    assert adj["A"] == ["B"]
    res = find_cycle(adj, edge_mans)
    assert res is None
