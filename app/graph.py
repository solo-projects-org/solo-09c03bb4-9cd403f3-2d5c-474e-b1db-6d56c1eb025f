"""纯函数：箱序图的成环检测与排位计算。

模型：同一钻孔内每个箱号是一个节点；一份清单 [A, B, C]（由浅到深）
给出边 A→B、B→C（去重后相邻箱之间）。多份清单合并成一张有向图。

排位语义（相容箱序 = 拓扑排序）：
- 最早排位 = 1 + 能到达该箱的祖先数（不含自身），即拓扑排序中可放置的最前位置；
- 最晚排位 = 节点总数 - 该箱能到达的后代数（不含自身），即可放置的最后位置。
两个界都可由某个拓扑排序实际达到（DAG 的可达集定界性质）。
- 最早 = 最晚 时该箱在所有相容箱序中位置唯一，标记为可补录。
"""
from __future__ import annotations

import sys
from collections import deque
from typing import Dict, List, Sequence, Set, Tuple

sys.setrecursionlimit(100_000)


class CyclicError(Exception):
    """合并后的箱序关系成环。"""

    def __init__(self, cycle: List[str], provenance: List[dict]):
        self.cycle = cycle
        self.provenance = provenance
        super().__init__(f"cyclic box order: {' -> '.join(cycle)}")


def dedup_keep_order(box_nos: Sequence[str]) -> List[str]:
    """同一份清单内同一箱号只算一箱，保留第一次出现的位置。"""
    seen: Set[str] = set()
    result: List[str] = []
    for b in box_nos:
        if b not in seen:
            seen.add(b)
            result.append(b)
    return result


def build_adjacency(
    edges: Sequence[Tuple[str, str]],
) -> Dict[str, List[str]]:
    adj: Dict[str, List[str]] = {}
    for src, dst in edges:
        adj.setdefault(src, []).append(dst)
        adj.setdefault(dst, [])
    # 去重邻接（不同清单可能给出同一条边）并排序，输出稳定
    return {n: sorted(set(ns)) for n, ns in adj.items()}


def find_cycle(
    adj: Dict[str, List[str]],
    edge_manifests: Dict[Tuple[str, str], List[str]],
) -> Tuple[List[str], List[dict]] | None:
    """DFS 三色法找环，返回 (环上节点（首尾相接）, 每条边的来源清单)。"""
    WHITE, GRAY, BLACK = 0, 1, 2
    color: Dict[str, int] = {n: WHITE for n in adj}
    parent: Dict[str, str | None] = {n: None for n in adj}

    def dfs(u: str) -> List[str] | None:
        color[u] = GRAY
        for v in adj.get(u, []):
            if color[v] == WHITE:
                parent[v] = u
                found = dfs(v)
                if found is not None:
                    return found
            elif color[v] == GRAY:
                # 回溯得到环：v ... u 再回到 v
                cycle = [v]
                cur = u
                while cur != v:
                    cycle.append(cur)
                    cur = parent[cur]  # type: ignore[assignment]
                cycle.append(v)
                cycle.reverse()
                return cycle
        color[u] = BLACK
        return None

    for node in sorted(adj):
        if color[node] == WHITE:
            cyc = dfs(node)
            if cyc is not None:
                provenance = []
                for a, b in zip(cyc, cyc[1:]):
                    provenance.append(
                        {
                            "from_box": a,
                            "to_box": b,
                            "manifests": sorted(edge_manifests.get((a, b), [])),
                        }
                    )
                return cyc, provenance
    return None


def reachable_sets(
    nodes: Sequence[str], adj: Dict[str, List[str]]
) -> Tuple[Dict[str, Set[str]], Dict[str, Set[str]]]:
    """返回 (ancestors[x], descendants[x])，均不含 x 自身。迭代 DFS。"""
    descendants: Dict[str, Set[str]] = {n: set() for n in nodes}
    for start in nodes:
        stack: List[str] = list(adj.get(start, []))
        seen: Set[str] = set()
        while stack:
            u = stack.pop()
            if u in seen:
                continue
            seen.add(u)
            stack.extend(adj.get(u, []))
        descendants[start] = seen

    ancestors: Dict[str, Set[str]] = {n: set() for n in nodes}
    for n in nodes:
        for d in descendants[n]:
            ancestors[d].add(n)
    return ancestors, descendants


def compute_positions(
    nodes: Sequence[str], adj: Dict[str, List[str]]
) -> Dict[str, dict]:
    """计算每个箱子在所有相容箱序中的最早/最晚排位及可补录标记。"""
    node_set = set(nodes)
    ancestors, descendants = reachable_sets(nodes, adj)
    total = len(nodes)
    out: Dict[str, dict] = {}
    for n in nodes:
        earliest = 1 + len(ancestors[n])
        latest = total - len(descendants[n])
        out[n] = {
            "box_no": n,
            "earliest_position": earliest,
            "latest_position": latest,
            "reachable": n in node_set,
            "catalogable": earliest == latest,
        }
    return out


def topo_order(nodes: Sequence[str], adj: Dict[str, List[str]]) -> List[str]:
    """Kahn 拓扑排序（仅用于辅助校验/展示），排序键固定保证确定性。"""
    indeg: Dict[str, int] = {n: 0 for n in nodes}
    for u in nodes:
        for v in adj.get(u, []):
            indeg[v] += 1
    queue: deque[str] = deque(sorted(n for n in nodes if indeg[n] == 0))
    order: List[str] = []
    while queue:
        u = queue.popleft()
        order.append(u)
        for v in adj.get(u, []):
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    if len(order) != len(nodes):
        raise ValueError("graph is not a DAG")
    return order
