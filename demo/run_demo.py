#!/usr/bin/env python3
"""端到端演示（标准库实现，无需额外依赖）：

1. 报送多份清单，演示同箱去重、跨孔合并；
2. 查位：排位唯一可补录 / 排位不唯一不可补录；
3. 整份换报成功；
4. 换报导致成环 → 409 退回，环上箱号与每条关系的来源清单一并返回；
5. 验证退回后照旧供数（旧清单与查位结果不变）；
6. 测长单：整份报送、各回次采取率可达区间试算；
7. 箱号齐全但整单长度对不上 → 不出采取率、测长单保留；
8. 缺档箱列出；清单换报补箱/丢箱后状态翻转；
9. 更正失败（422 非法单据）保留原单；无单/未知回次 404。

用法：
  python demo/run_demo.py            # 默认 http://127.0.0.1:8000
  BASE_URL=http://localhost:8000 python demo/run_demo.py
"""
import json
import os
import sys
import urllib.error
import urllib.request

# 允许以 `python -I demo/run_demo.py` 方式运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8000")


def call(method: str, path: str, payload=None):
    data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def banner(t):
    print("\n" + "=" * 72 + f"\n{t}\n" + "=" * 72)


def main() -> int:
    print(f"目标服务: {BASE}")
    status, body = call("GET", "/health")
    assert status == 200, f"服务未就绪: {status} {body}"
    print(f"[health] {status} {body}")

    banner("场景一：ZK-01 报送两份清单，关系合并后为链 A→B→C→D")
    for mn, boxes in [("QD-1", ["A", "B", "C"]), ("QD-2", ["C", "D"])]:
        s, b = call("POST", f"/boreholes/ZK-01/manifests/{mn}",
                    {"manifest_no": mn, "box_nos": boxes})
        print(f"[POST {mn}] {s} action={b['action']} 现行箱子={b['current_boxes']}")

    banner("场景二：ZK-02 跨清单形成分叉，演示排位不唯一")
    # QD-3: A B C；QD-4: B D → C 与 D 无先后关系
    for mn, boxes in [("QD-3", ["A", "B", "C"]), ("QD-4", ["B", "D"])]:
        s, b = call("POST", f"/boreholes/ZK-02/manifests/{mn}",
                    {"manifest_no": mn, "box_nos": boxes})
        print(f"[POST {mn}] {s} 现行箱子={b['current_boxes']}")

    banner("查位（同一已提交快照，只读现行状态表）")
    for bh, box in [("ZK-01", "B"), ("ZK-01", "D"), ("ZK-02", "B"),
                    ("ZK-02", "C"), ("ZK-02", "D")]:
        s, b = call("GET", f"/boreholes/{bh}/boxes/{box}/position")
        print(f"[GET {bh}/{box}] {s} 最早={b['earliest_position']} "
              f"最晚={b['latest_position']} 可补录={b['catalogable']}（{b['note']}）")

    s, b = call("GET", "/boreholes/ZK-02/boxes")
    print(f"[GET ZK-02 全部箱] {s}")
    for row in b["boxes"]:
        print(f"  {row['box_no']}: 排位区间 [{row['earliest_position']}, "
              f"{row['latest_position']}] 可补录={row['catalogable']}")

    banner("场景三：ZK-03 整份换报（正常）")
    s, b = call("POST", "/boreholes/ZK-03/manifests/QD-5",
                {"manifest_no": "QD-5", "box_nos": ["A", "B", "C"]})
    print(f"[初次报送 QD-5] {s} {b['box_count_deduped']} 箱")
    s, b = call("PUT", "/boreholes/ZK-03/manifests/QD-5",
                {"manifest_no": "QD-5", "box_nos": ["A", "X", "C", "C"]})
    print(f"[换报 QD-5] {s} action={b['action']} 去重后={b['box_count_deduped']} 箱 "
          f"重复={b['duplicate_boxes']} 现行箱子={b['current_boxes']}")

    banner("场景四：ZK-04 换报导致成环 → 409 整份退回")
    s, b = call("POST", "/boreholes/ZK-04/manifests/QD-6",
                {"manifest_no": "QD-6", "box_nos": ["A", "B"]})
    print(f"[QD-6 报送 A→B] {s}")
    s, b = call("POST", "/boreholes/ZK-04/manifests/QD-7",
                {"manifest_no": "QD-7", "box_nos": ["B", "C"]})
    print(f"[QD-7 报送 B→C] {s}")
    # 换报 QD-7 为 B→C→A，与 QD-6 的 A→B 合成环 A→B→C→A
    s, b = call("PUT", "/boreholes/ZK-04/manifests/QD-7",
                {"manifest_no": "QD-7", "box_nos": ["B", "C", "A"]})
    print(f"[换报 QD-7] HTTP {s} {b['error']}")
    print(f"  环上箱号: {' → '.join(b['cycle'])}")
    for e in b["cycle_provenance"]:
        print(f"  关系 {e['from_box']}→{e['to_box']} 出自清单: {', '.join(e['manifests'])}")
    print(f"  说明: {b['message']}")

    banner("退回后照旧供数核验")
    s, b = call("GET", "/boreholes/ZK-04/manifests")
    for m in b:
        print(f"  现行清单 {m['manifest_no']}: {m['box_nos']}")
    s, b = call("GET", "/boreholes/ZK-04/boxes/C/position")
    print(f"  C 箱查位: 最早={b['earliest_position']} 最晚={b['latest_position']} "
          f"可补录={b['catalogable']}（与退回前一致）")

    banner("附加：查询不存在的箱子 → 404")
    s, b = call("GET", "/boreholes/ZK-04/boxes/NO-SUCH/position")
    print(f"[GET NO-SUCH] {s} {b['message']}")

    # ======================= 测长单与采取率区间 =======================

    banner("场景五：ZK-10 报送测长单并试算各回次采取率区间")
    sheet = {
        "runs": [
            {"run_no": "R1", "footage_cm": 100},
            {"run_no": "R2", "footage_cm": 100},
        ],
        "boxes": [
            # B1 混装 R1/R2；B2 只可能装 R2（80cm 是 R2 必兜的量）
            {"box_no": "B1", "measured_cm": 50, "candidate_runs": ["R1", "R2"]},
            {"box_no": "B2", "measured_cm": 80, "candidate_runs": ["R2"]},
            {"box_no": "B3", "measured_cm": 0, "candidate_runs": ["R1", "R2"]},
        ],
    }
    # 现行清单先把三个箱子全部建档（B3 实测 0：空箱也在档、参与缺档核对）
    s, b = call("PUT", "/boreholes/ZK-10/manifests/QD-10",
                {"manifest_no": "QD-10", "box_nos": ["B1", "B2", "B3"]})
    print(f"[清单 QD-10] {s} 现行箱子={b['current_boxes']}")
    s, b = call("PUT", "/boreholes/ZK-10/length-sheet", sheet)
    print(f"[测长单报送] {s} action={b['action']} 进尺合计={b['total_footage_cm']}cm "
          f"实测合计={b['total_measured_cm']}cm")
    for run in ("R1", "R2"):
        s, b = call("GET", f"/boreholes/ZK-10/runs/{run}/recovery")
        rec = b["recovery"]
        print(f"[回次 {run}] {s} {b['status']}: 岩芯 {rec['min_core_cm']}~"
              f"{rec['max_core_cm']}cm / 进尺 {rec['footage_cm']}cm → "
              f"采取率 {rec['min_recovery_rate']:.3f} ~ {rec['max_recovery_rate']:.3f}")
    print("  手算核验：B2 的 80cm 只能给 R2；B1 的 50cm 在 R1/R2 间拆，"
          "R2 进尺 100 封顶 → R1 得 30~50cm，R2 得 80~100cm")

    banner("场景六：ZK-11 箱号齐全但整单长度对不上 → 不出采取率，测长单保留")
    call("PUT", "/boreholes/ZK-11/manifests/QD-11",
         {"manifest_no": "QD-11", "box_nos": ["B1", "B2"]})
    bad_sheet = {
        "runs": [
            {"run_no": "R1", "footage_cm": 10},
            {"run_no": "R2", "footage_cm": 10},
        ],
        # B1 的 15cm 只能给进尺 10 的 R1，排不下；总量 20 与总进尺 20 相等也救不了
        "boxes": [
            {"box_no": "B1", "measured_cm": 15, "candidate_runs": ["R1"]},
            {"box_no": "B2", "measured_cm": 5, "candidate_runs": ["R2"]},
        ],
    }
    s, b = call("PUT", "/boreholes/ZK-11/length-sheet", bad_sheet)
    print(f"[测长单报送] {s} action={b['action']}（单据照常留档，可行性留到查询时判）")
    s, b = call("GET", "/boreholes/ZK-11/runs/R1/recovery")
    print(f"[查 R1] {s} status={b['status']} recovery={b['recovery']}")
    print(f"  说明: {b['message']}")
    s, b = call("GET", "/boreholes/ZK-11/length-sheet")
    print(f"[测长单仍在] {s} 箱条数={b['box_count']}（两种异常都保留单据）")

    banner("场景七：ZK-12 报送后缺档；清单换报补箱后恢复供数")
    missing_sheet = {
        "runs": [
            {"run_no": "R1", "footage_cm": 100},
            {"run_no": "R2", "footage_cm": 100},
            {"run_no": "R3", "footage_cm": 100},
        ],
        "boxes": [
            {"box_no": "B1", "measured_cm": 60, "candidate_runs": ["R1", "R2"]},
            {"box_no": "B2", "measured_cm": 60, "candidate_runs": ["R2", "R3"]},
            {"box_no": "B3", "measured_cm": 80,
             "candidate_runs": ["R1", "R2", "R3"]},
        ],
    }
    call("PUT", "/boreholes/ZK-12/manifests/QD-12",
         {"manifest_no": "QD-12", "box_nos": ["B1", "B2"]})  # 只有 B1、B2 在档
    call("PUT", "/boreholes/ZK-12/length-sheet", missing_sheet)
    s, b = call("GET", "/boreholes/ZK-12/runs/R2/recovery")
    print(f"[初次查 R2] {s} status={b['status']} 缺档箱={b['missing_boxes']} "
          f"recovery={b['recovery']}")
    # 整份换报清单，把 B3 补进现行清单
    s, b = call("PUT", "/boreholes/ZK-12/manifests/QD-12",
                {"manifest_no": "QD-12", "box_nos": ["B1", "B2", "B3"]})
    print(f"[清单换报补 B3] {s} 现行箱子={b['current_boxes']}")
    s, b = call("GET", "/boreholes/ZK-12/runs/R2/recovery")
    rec = b["recovery"]
    print(f"[换报后查 R2] {s} status={b['status']}: 采取率 "
          f"{rec['min_recovery_rate']:.3f} ~ {rec['max_recovery_rate']:.3f}")
    # 再换报丢掉 B3，缺档应再次出现
    call("PUT", "/boreholes/ZK-12/manifests/QD-12",
         {"manifest_no": "QD-12", "box_nos": ["B1", "B2"]})
    s, b = call("GET", "/boreholes/ZK-12/runs/R2/recovery")
    print(f"[再次换报丢掉 B3] status={b['status']} 缺档箱={b['missing_boxes']}")

    banner("场景八：ZK-13 更正测长单失败（非法单据 422）→ 原单保留")
    call("PUT", "/boreholes/ZK-13/manifests/QD-13",
         {"manifest_no": "QD-13", "box_nos": ["B1"]})
    good_sheet = {
        "runs": [{"run_no": "R1", "footage_cm": 100}],
        "boxes": [{"box_no": "B1", "measured_cm": 40, "candidate_runs": ["R1"]}],
    }
    s, b = call("PUT", "/boreholes/ZK-13/length-sheet", good_sheet)
    print(f"[原单报送] {s} action={b['action']}")
    # 进尺必须为正、实测长度非负、候选回次必须已登记——逐项触发校验
    invalid_payloads = [
        ("进尺为 0", {
            "runs": [{"run_no": "R1", "footage_cm": 0}],
            "boxes": [{"box_no": "B1", "measured_cm": 40,
                       "candidate_runs": ["R1"]}]}),
        ("实测长度为负", {
            "runs": [{"run_no": "R1", "footage_cm": 100}],
            "boxes": [{"box_no": "B1", "measured_cm": -5,
                       "candidate_runs": ["R1"]}]}),
        ("候选回次未登记", {
            "runs": [{"run_no": "R1", "footage_cm": 100}],
            "boxes": [{"box_no": "B1", "measured_cm": 40,
                       "candidate_runs": ["RX"]}]}),
    ]
    for label, payload in invalid_payloads:
        s, b = call("PUT", "/boreholes/ZK-13/length-sheet", payload)
        print(f"[更正失败·{label}] HTTP {s} error={b.get('detail', [{}])[0].get('type', b)}")
    s, b = call("GET", "/boreholes/ZK-13/length-sheet")
    print(f"[原单保留] {s} 进尺={b['runs'][0]['footage_cm']}cm "
          f"实测={b['boxes'][0]['measured_cm']}cm")
    s, b = call("GET", "/boreholes/ZK-13/runs/R1/recovery")
    rec = b["recovery"]
    print(f"[原单照旧供数] 采取率 {rec['min_recovery_rate']:.3f} ~ "
          f"{rec['max_recovery_rate']:.3f}")

    banner("附加：无测长单 / 回次未登记 → 404")
    s, b = call("GET", "/boreholes/ZK-99/runs/R1/recovery")
    print(f"[无测长单] {s} {b['message']}")
    s, b = call("GET", "/boreholes/ZK-10/runs/NOPE/recovery")
    print(f"[回次未登记] {s} {b['message']}")

    print("\n演示完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
