"""纯函数：测长单分摊的可行性与各回次可达长度区间（整数厘米）。

问题模型
--------
一份测长单给出：
- 每个回次 r 的进尺 footage[r]（正整数）；
- 每个箱 b 的实测长度 measured[b]（非负整数）与可能所属回次集合 candidates[b]。

一次“可行分摊”把每个箱的实测长度全部分给它可能所属的回次（一个箱可拆分给
多个回次，每一单位长度只计一次），且每个回次分到的总长度不超过进尺。

等价为整数最大流网络（容量均为整数，Dinic 给出整数流，天然满足厘米整数约束）：

    源点 S --(measured[b])--> 箱节点 b --(INF)--> 回次节点 r --(footage[r])--> 汇点 T
    （箱 b 仅向 candidates[b] 中的回次连边）

- 整单可分摊  ⇔  maxflow(S→T) == sum(measured)
- 回次 r 可达的最短长度 = T − maxflow(去掉边 r→T 后的网络)
  （去掉 r 后能排走的量越多，r 必须兜下的量越少；剩余量在任何可行分摊中都只能给 r）
- 回次 r 可达的最长长度：两级最大流——先在“只经过 r→T 这条回次边”的子网上
  跑满（凡能走 r 的流量先走 r），再在完整残量网络上把总流补到 T。
  由（增广路）最大流的字典序性质，第二阶段的增广路不会减少 r 边上已得的流量，
  故第一阶段结束时 r 边的流量即所有可行分摊中 r 能达到的最大值。

长度为 0 的箱不参与网络（没有需要分摊的量），但仍在缺档箱核对范围内。
"""
from __future__ import annotations

from collections import deque
from typing import Dict, Iterable, List, Mapping, Sequence, Set, Tuple

# 容量上界：Python int 无溢出风险，取一个远大于任何真实总进尺/总长度的值。
INF = 10**18


class _Dinic:
    """整数容量 Dinic 最大流（邻接表，反向边成对存放）。"""

    def __init__(self, n: int):
        self.n = n
        self.graph: List[List[dict]] = [[] for _ in range(n)]

    def add_edge(self, u: int, v: int, cap: int) -> dict:
        forward = {"to": v, "rev": len(self.graph[v]), "cap": cap, "init": cap}
        backward = {"to": u, "rev": len(self.graph[u]), "cap": 0, "init": 0}
        self.graph[u].append(forward)
        self.graph[v].append(backward)
        return forward

    def _bfs(self, s: int, t: int) -> List[int]:
        level = [-1] * self.n
        level[s] = 0
        q: deque[int] = deque([s])
        while q:
            u = q.popleft()
            for e in self.graph[u]:
                if e["cap"] > 0 and level[e["to"]] < 0:
                    level[e["to"]] = level[u] + 1
                    q.append(e["to"])
        return level

    def _dfs(self, u: int, t: int, pushed: int, level: List[int], it: List[int]) -> int:
        if u == t or pushed == 0:
            return pushed
        while it[u] < len(self.graph[u]):
            e = self.graph[u][it[u]]
            if e["cap"] > 0 and level[e["to"]] == level[u] + 1:
                d = self._dfs(e["to"], t, min(pushed, e["cap"]), level, it)
                if d > 0:
                    e["cap"] -= d
                    self.graph[e["to"]][e["rev"]]["cap"] += d
                    return d
            it[u] += 1
        return 0

    def max_flow(self, s: int, t: int, limit: int | None = None) -> int:
        """求 s→t 最大流；limit 给定时流量达到 limit 即提前停止。"""
        flow = 0
        cap_left = INF if limit is None else limit
        while cap_left > 0:
            level = self._bfs(s, t)
            if level[t] < 0:
                break
            it = [0] * self.n
            while cap_left > 0:
                pushed = self._dfs(s, t, cap_left, level, it)
                if pushed == 0:
                    break
                flow += pushed
                cap_left -= pushed
        return flow

    def edge_flow(self, edge: dict) -> int:
        """某条正向边当前承载的流量。"""
        return edge["init"] - edge["cap"]


def _build_network(
    runs: Sequence[str],
    footage: Mapping[str, int],
    boxes: Sequence[str],
    measured: Mapping[str, int],
    candidates: Mapping[str, Sequence[str]],
    *,
    enabled_runs: Iterable[str] | None = None,
) -> Tuple[_Dinic, dict, int, int, Dict[str, dict]]:
    """建网。enabled_runs 给定时只保留这些回次到汇点的边（用于两级最大流）。

    返回 (dinic, 节点编号, 源点, 汇点, 回次边句柄)。
    """
    enabled: Set[str] | None = None if enabled_runs is None else set(enabled_runs)
    # 节点布局：0=源点；1..nb=箱；nb+1..nb+nr=回次；最后一个=汇点
    nb = len(boxes)
    nr = len(runs)
    source = 0
    sink = nb + nr + 1
    dinic = _Dinic(sink + 1)

    box_idx = {b: i + 1 for i, b in enumerate(boxes)}
    run_idx = {r: nb + 1 + i for i, r in enumerate(runs)}

    for b in boxes:
        if measured[b] > 0:
            dinic.add_edge(source, box_idx[b], measured[b])
        for r in candidates[b]:
            dinic.add_edge(box_idx[b], run_idx[r], INF)

    run_edges: Dict[str, dict] = {}
    for r in runs:
        if enabled is None or r in enabled:
            run_edges[r] = dinic.add_edge(run_idx[r], sink, footage[r])
    return dinic, box_idx, source, sink, run_edges


def feasible_allocation(
    runs: Sequence[str],
    footage: Mapping[str, int],
    boxes: Sequence[str],
    measured: Mapping[str, int],
    candidates: Mapping[str, Sequence[str]],
) -> bool:
    """整单是否存在满足全部约束的分摊。"""
    total = sum(measured.values())
    if total == 0:
        return True  # 没有需要分摊的长度，空分摊即可行
    dinic, _, source, sink, _ = _build_network(
        runs, footage, boxes, measured, candidates
    )
    return dinic.max_flow(source, sink, limit=total) == total


def run_length_bounds(
    runs: Sequence[str],
    footage: Mapping[str, int],
    boxes: Sequence[str],
    measured: Mapping[str, int],
    candidates: Mapping[str, Sequence[str]],
    target_run: str,
) -> Tuple[int, int]:
    """返回目标回次在所有整单可行分摊中能达到的（最短长度, 最长长度），单位厘米。

    调用前应先用 feasible_allocation 确认整单可分摊，否则结果无定义。
    """
    total = sum(measured.values())

    # ---- 最长：先在仅经 target_run 回次边的子网上跑满，再补流到 T ----
    dinic_max, _, source, sink, run_edges = _build_network(
        runs, footage, boxes, measured, candidates, enabled_runs=[target_run]
    )
    dinic_max.max_flow(source, sink, limit=total)
    longest_edge = run_edges[target_run]
    longest = dinic_max.edge_flow(longest_edge)
    if longest < total:
        # 在残量网络上放开其余回次边，把总流补到 T（不新建网络，保持已得流量）
        nb = len(boxes)
        run_idx = {r: nb + 1 + i for i, r in enumerate(runs)}
        for r in runs:
            if r != target_run:
                dinic_max.add_edge(run_idx[r], sink, footage[r])
        dinic_max.max_flow(source, sink, limit=total - longest)
        longest = dinic_max.edge_flow(longest_edge)

    # ---- 最短：去掉 target_run 的回次边后，其余回次最多能排走多少 ----
    dinic_min, _, source, sink, run_edges = _build_network(
        runs, footage, boxes, measured, candidates,
        enabled_runs=[r for r in runs if r != target_run],
    )
    diverted = dinic_min.max_flow(source, sink, limit=total)
    shortest = total - diverted
    return shortest, longest
