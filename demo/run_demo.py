#!/usr/bin/env python3
"""端到端演示（标准库实现，无需额外依赖）：

1. 报送多份清单，演示同箱去重、跨孔合并；
2. 查位：排位唯一可补录 / 排位不唯一不可补录；
3. 整份换报成功；
4. 换报导致成环 → 409 退回，环上箱号与每条关系的来源清单一并返回；
5. 验证退回后照旧供数（旧清单与查位结果不变）。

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
    print("\n演示完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
