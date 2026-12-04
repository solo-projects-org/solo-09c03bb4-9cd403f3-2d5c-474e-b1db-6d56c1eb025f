"""单元测试：测长单分摊的可行性与回次可达长度区间（整数最大流）。"""
import pytest

from app.allocation import feasible_allocation, run_length_bounds


def test_two_runs_split_box_ranges():
    # R1/R2 进尺各 100；B1=50 可属 R1/R2，B2=80 只能属 R2；总长 130
    runs = ["R1", "R2"]
    footage = {"R1": 100, "R2": 100}
    boxes = ["B1", "B2"]
    measured = {"B1": 50, "B2": 80}
    candidates = {"B1": ["R1", "R2"], "B2": ["R2"]}
    assert feasible_allocation(runs, footage, boxes, measured, candidates)
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R1") == (30, 50)
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R2") == (80, 100)


def test_three_runs_demo_ranges():
    # R1/R2/R3 进尺各 100；B1=60[R1,R2] B2=60[R2,R3] B3=80[R1,R2,R3]；T=200
    runs = ["R1", "R2", "R3"]
    footage = {r: 100 for r in runs}
    boxes = ["B1", "B2", "B3"]
    measured = {"B1": 60, "B2": 60, "B3": 80}
    candidates = {
        "B1": ["R1", "R2"],
        "B2": ["R2", "R3"],
        "B3": ["R1", "R2", "R3"],
    }
    assert feasible_allocation(runs, footage, boxes, measured, candidates)
    # 三个回次最短都可达 0：
    # R1=0：B1→R2 60，B2 拆 R2 40+R3 20，B3→R3 80（R2/R3 各 100）；
    # R2=0：B1→R1 60，B2→R3 60，B3 拆 R1 40+R3 40（R1/R3 各 100）；
    # R3=0：B1 拆 R1 20+R2 40，B2→R2 60，B3→R1 80（R1/R2 各 100）。
    # 最长都受进尺封顶为 100。
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R1") == (0, 100)
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R2") == (0, 100)
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R3") == (0, 100)


def test_unique_allocation_min_equals_max():
    # 每个箱只可能属于一个回次时，分摊唯一，最短=最长
    runs = ["R1", "R2"]
    footage = {"R1": 100, "R2": 50}
    boxes = ["B1", "B2", "B3"]
    measured = {"B1": 40, "B2": 30, "B3": 20}
    candidates = {"B1": ["R1"], "B2": ["R1"], "B3": ["R2"]}
    assert feasible_allocation(runs, footage, boxes, measured, candidates)
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R1") == (70, 70)
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R2") == (20, 20)


def test_infeasible_box_exceeds_single_run_footage():
    # B1=15 只能给 R1（进尺 10），排不下 → 整单不可行
    runs = ["R1", "R2"]
    footage = {"R1": 10, "R2": 10}
    boxes = ["B1", "B2"]
    measured = {"B1": 15, "B2": 5}
    candidates = {"B1": ["R1"], "B2": ["R2"]}
    assert not feasible_allocation(runs, footage, boxes, measured, candidates)


def test_infeasible_total_exceeds_total_footage():
    runs = ["R1"]
    footage = {"R1": 10}
    boxes = ["B1", "B2"]
    measured = {"B1": 6, "B2": 6}
    candidates = {"B1": ["R1"], "B2": ["R1"]}
    assert not feasible_allocation(runs, footage, boxes, measured, candidates)


def test_zero_measured_boxes_feasible():
    runs = ["R1"]
    footage = {"R1": 100}
    boxes = ["B1", "B2"]
    measured = {"B1": 0, "B2": 0}
    candidates = {"B1": ["R1"], "B2": ["R1"]}
    assert feasible_allocation(runs, footage, boxes, measured, candidates)
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R1") == (0, 0)


def test_run_not_referenced_by_any_box_gets_zero():
    runs = ["R1", "R2"]
    footage = {"R1": 100, "R2": 100}
    boxes = ["B1"]
    measured = {"B1": 30}
    candidates = {"B1": ["R1"]}
    assert feasible_allocation(runs, footage, boxes, measured, candidates)
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R2") == (0, 0)
    assert run_length_bounds(runs, footage, boxes, measured, candidates, "R1") == (30, 30)


def test_large_integer_lengths_stay_integral():
    # 厘米级大数值：全程整数容量，结果仍为整数且性能正常
    runs = ["R1", "R2"]
    footage = {"R1": 5_000_000, "R2": 5_000_000}
    boxes = ["B1", "B2", "B3"]
    measured = {"B1": 3_200_000, "B2": 2_800_000, "B3": 1_500_000}
    candidates = {"B1": ["R1", "R2"], "B2": ["R1", "R2"], "B3": ["R2"]}
    assert feasible_allocation(runs, footage, boxes, measured, candidates)
    lo, hi = run_length_bounds(runs, footage, boxes, measured, candidates, "R1")
    assert isinstance(lo, int) and isinstance(hi, int)
    # 去掉 R1 后 750 万流量全挤 R2（容量 500 万）→ R1 最短 250 万；
    # R1 最长受进尺封顶为 500 万
    assert (lo, hi) == (2_500_000, 5_000_000)
    lo2, hi2 = run_length_bounds(runs, footage, boxes, measured, candidates, "R2")
    assert (lo2, hi2) == (2_500_000, 5_000_000)


def test_bounds_within_footage_and_integer_splits():
    # 随机化性质抽检：枚举小网络的全部整数分摊，区间必须与枚举一致
    import itertools
    runs = ["R1", "R2", "R3"]
    footage = {"R1": 6, "R2": 6, "R3": 6}
    boxes = ["B1", "B2"]
    measured = {"B1": 4, "B2": 4}
    candidates = {"B1": ["R1", "R2"], "B2": ["R2", "R3"]}

    feasible_runs = {r: [] for r in runs}
    # 枚举 B1 在 (R1,R2) 间的整数拆分与 B2 在 (R2,R3) 间的整数拆分
    for x1 in range(measured["B1"] + 1):
        alloc_b1 = {"R1": x1, "R2": measured["B1"] - x1}
        for x2 in range(measured["B2"] + 1):
            alloc_b2 = {"R2": x2, "R3": measured["B2"] - x2}
            totals = {r: alloc_b1.get(r, 0) + alloc_b2.get(r, 0) for r in runs}
            if all(totals[r] <= footage[r] for r in runs):
                for r in runs:
                    feasible_runs[r].append(totals[r])

    assert feasible_allocation(runs, footage, boxes, measured, candidates)
    for r in runs:
        lo, hi = run_length_bounds(runs, footage, boxes, measured, candidates, r)
        assert (lo, hi) == (min(feasible_runs[r]), max(feasible_runs[r]))
        assert 0 <= lo <= hi <= footage[r]


@pytest.mark.parametrize("target", ["R1", "R2"])
def test_recompute_is_deterministic(target):
    runs = ["R1", "R2"]
    footage = {"R1": 100, "R2": 100}
    boxes = ["B1", "B2"]
    measured = {"B1": 50, "B2": 80}
    candidates = {"B1": ["R1", "R2"], "B2": ["R2"]}
    first = run_length_bounds(runs, footage, boxes, measured, candidates, target)
    second = run_length_bounds(runs, footage, boxes, measured, candidates, target)
    assert first == second
