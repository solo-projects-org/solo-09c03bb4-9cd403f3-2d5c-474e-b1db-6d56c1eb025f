# 钻孔岩芯箱目录补录服务

旧钻孔缺失总箱单时，档案员按钻孔逐份报送岩芯箱清单，系统合并各清单的
“由浅到深”先后关系；对位置能唯一确定的箱子，标记为**可补录**进目录。
针对岩芯箱混装多个回次的情况，另按钻孔保存一份**测长单**，在整单全部可行
分摊中给出每个回次实际可达的最短/最长岩芯长度与**采取率区间**。

技术栈：FastAPI + SQLite（WAL）+ Docker Compose，纯标准库可跑演示脚本；
分摊计算为自实现的整数最大流（Dinic），不引入任何求解器依赖。

## 一、业务规则

### 箱单与排位

1. **按钻孔接收清单**：每份清单含清单号 `manifest_no` 和由浅到深的箱号序列
   `box_nos`；同一份清单内同一箱号只算一箱（保留首次出现位置，重复项在响应中提示）。
2. **同孔同箱号即同一节点**：不同清单中的相同箱号合并为一个箱子；
   清单内相邻箱给出有向边（浅 → 深），所有清单的边合并成该孔的箱序图。
3. **整份换报**：`PUT` 同一清单号即整份替换；先剔除该清单的旧边再叠加新边。
4. **成环退回**：合并后若成环，本次报送**整份回滚、旧状态不变**，返回
   HTTP 409，报文体给出环上箱号（首尾相接）以及环上每条关系出自哪份清单。
5. **查位**：只统计现行清单中出现的箱子。对箱 x，在所有相容箱序（拓扑排序）中：
   - 最早排位 = 1 + x 的祖先数（能到达 x 的箱子数，不含自身）
   - 最晚排位 = 总箱数 − x 的后代数（x 能到达的箱子数，不含自身）
   - 两个界都可由某个拓扑排序实际达到；最早 = 最晚时排位唯一，`catalogable=true`。

### 测长单与采取率

6. **每孔一份测长单**：`PUT /boreholes/{bh}/length-sheet` 整份报送，重复 PUT
   即整份更正（不存在则新建）。单据内容：
   - 各回次进尺 `footage_cm`（正整数厘米）；
   - 每箱实测岩芯长度 `measured_cm`（非负整数厘米）及该箱**可能装了哪些回次**
     `candidate_runs`（至少一个，且必须是单上已登记的回次）。
   - 回次号、箱号在单内均不得重复；长度字段严格校验整数（小数/负数/零进尺 → 422）。
7. **分摊约束**：每个箱的实测长度须**全部分给**可能所属的回次，可拆分、不能
   重计；每个回次分到的总长度不得超过其进尺。等价为整数最大流网络：
   `源点 →(实测长度) 箱 →(∞) 候选回次 →(进尺) 汇点`。整单可分摊
   ⇔ 最大流 = 实测长度总和（整数容量 ⇒ 得到的就是整数厘米分摊）。
8. **可达区间**：查某回次 r，返回整单**所有可行分摊**中 r 实际能达到的最短/最长
   岩芯长度，以及各自除以进尺的采取率：
   - 最短 = 总量 T − “去掉 r 的回次边后”的最大流（其余回次最多能排走多少）；
   - 最长 = 两级最大流：先在仅经 r 的子网上跑满，再在残量网络上补流到 T。
9. **缺档与对不上**（查询时对照**现行清单**判定，两种情况都保留测长单、不出采取率）：
   - 单上有箱未见于该孔任何现行清单 → `status=missing_boxes`，列出 `missing_boxes`；
   - 箱号齐全但整单无法分摊 → `status=infeasible`（长度对不上）。
   - 缺档优先：既缺档又对不上时先报缺档。现行清单里有、测长单没测的箱不算缺档，
     只是不参与分摊。
10. **更正失败保留原单**：非法单据在入站校验阶段即 422 拒绝、不落库；事务内
    任何其它异常整体回滚，原已提交单据不变，查询照旧供数。
11. **快照隔离**：查询在单个数据库连接（单个 WAL 快照）内同时读已提交测长单与
    现行清单状态表，保证“同一已提交状态”。

## 二、启动

```bash
docker compose up --build
# 服务: http://localhost:8000  交互式文档: /docs
```

数据持久化在命名卷 `corebox-data`（容器内 `/data/corebox.db`）。

本地无 Docker 时（Python 3.11+）：

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r app/requirements.txt
COREBOX_DB=/tmp/corebox.db uvicorn app.main:app --port 8000
```

## 三、试跑

服务启动后另开终端：

```bash
python demo/run_demo.py
```

覆盖：链上箱子全部可补录、分叉箱子排位不唯一、整份换报成功、
换报成环被 409 退回（含环与来源清单）、退回后照旧供数、未知箱 404；
测长单采取率区间试算、整单长度对不上、缺档箱列出与清单换报后状态翻转、
更正失败保留原单、无单/未知回次 404。
`demo/requests.http` 为等价的 HTTP 请求样例（IDE REST 客户端可直接发）。

## 四、API 一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查 |
| POST | `/boreholes/{bh}/manifests/{mn}` | 接收清单（重复清单号 → 409） |
| PUT | `/boreholes/{bh}/manifests/{mn}` | 按清单号整份换报（不存在则新建） |
| GET | `/boreholes/{bh}/boxes/{box}/position` | 单箱最早/最晚排位与可补录标记 |
| GET | `/boreholes/{bh}/boxes` | 该孔全部现行箱子的排位区间 |
| GET | `/boreholes/{bh}/manifests` | 现行清单留档查看 |
| PUT | `/boreholes/{bh}/length-sheet` | 整份报送/更正测长单（每孔一份） |
| GET | `/boreholes/{bh}/length-sheet` | 读取已提交测长单（留档） |
| GET | `/boreholes/{bh}/runs/{run}/recovery` | 回次最短/最长岩芯长度与采取率区间 |

典型测长单报送：

```bash
curl -X PUT http://localhost:8000/boreholes/ZK-10/length-sheet \
  -H 'Content-Type: application/json' \
  -d '{"runs":[{"run_no":"R1","footage_cm":100},{"run_no":"R2","footage_cm":100}],
       "boxes":[{"box_no":"B1","measured_cm":50,"candidate_runs":["R1","R2"]},
                {"box_no":"B2","measured_cm":80,"candidate_runs":["R2"]}]}'
```

查询成功（HTTP 200，`status=ok`）：

```json
{
  "borehole_id": "ZK-10",
  "run_no": "R1",
  "status": "ok",
  "recovery": {
    "run_no": "R1",
    "footage_cm": 100,
    "min_core_cm": 30,
    "max_core_cm": 50,
    "min_recovery_rate": 0.3,
    "max_recovery_rate": 0.5
  },
  "missing_boxes": null,
  "message": "整单可分摊，区间为所有可行分摊中该回次实际可达的最短/最长值"
}
```

缺档 / 对不上（均 HTTP 200，`recovery=null`，测长单保留）：

```json
{"status": "missing_boxes", "missing_boxes": ["B3"], "recovery": null, "message": "……"}
{"status": "infeasible", "missing_boxes": null, "recovery": null, "message": "……"}
```

成环时返回（HTTP 409）：

```json
{
  "error": "cyclic_order",
  "borehole_id": "ZK-04",
  "manifest_no": "QD-7",
  "cycle": ["A", "B", "C", "A"],
  "cycle_provenance": [
    {"from_box": "A", "to_box": "B", "manifests": ["QD-6"]},
    {"from_box": "B", "to_box": "C", "manifests": ["QD-7"]},
    {"from_box": "C", "to_box": "A", "manifests": ["QD-7"]}
  ],
  "message": "各清单先后关系合并后成环，本次报送已退回，现行清单状态不变；……"
}
```

## 五、测试

```bash
pip install pytest httpx
python -m pytest tests/ -q
```

- `tests/test_graph.py`：图算法（成环、排位、去重）；
- `tests/test_allocation.py`：分摊可行性与回次区间，含小网络**全量整数枚举
  对照**（区间必须与枚举的最小/最大值一致）、大整数容量与确定性校验；
- `tests/test_api.py` / `tests/test_length_sheet.py`：接口级测试（临时库隔离），
  含 422 校验、缺档、对不上、更正事务回滚后原单照旧供数、换报后缺档状态翻转。

## 六、目录结构

```
app/
  main.py        FastAPI 路由与异常映射
  service.py     事务化报送/换报、基于现行状态的查位与采取率查询
  graph.py       纯函数：去重、成环检测（含来源）、可达集与排位计算
  allocation.py  纯函数：Dinic 整数最大流、分摊可行性与回次可达长度区间
  database.py    SQLite 连接、建表（WAL + 外键）
  schemas.py     Pydantic 模型
demo/            端到端演示脚本与 HTTP 请求样例
tests/           图算法/流网络单元测试 + 接口级测试（临时库隔离）
docker-compose.yml / Dockerfile
```
