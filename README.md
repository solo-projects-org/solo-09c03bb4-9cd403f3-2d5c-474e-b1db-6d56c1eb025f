# 钻孔岩芯箱目录补录服务

旧钻孔缺失总箱单时，档案员按钻孔逐份报送岩芯箱清单，系统合并各清单的
“由浅到深”先后关系；对位置能唯一确定的箱子，标记为**可补录**进目录。

技术栈：FastAPI + SQLite（WAL）+ Docker Compose，纯标准库可跑演示脚本。

## 一、业务规则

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
6. **快照隔离**：查位只在单个数据库连接（单个 WAL 快照）内读已提交的
   `current_boxes` / `current_relations` 物化状态，**不重读原始清单**
   （`manifest_entries` 仅留档）。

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
换报成环被 409 退回（含环与来源清单）、退回后照旧供数、未知箱 404。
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

典型报送：

```bash
curl -X PUT http://localhost:8000/boreholes/ZK-04/manifests/QD-7 \
  -H 'Content-Type: application/json' \
  -d '{"manifest_no":"QD-7","box_nos":["B","C","A"]}'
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

## 六、目录结构

```
app/
  main.py        FastAPI 路由与异常映射
  service.py     事务化报送/换报、基于现行状态的查位
  graph.py       纯函数：去重、成环检测（含来源）、可达集与排位计算
  database.py    SQLite 连接、建表（WAL + 外键）
  schemas.py     Pydantic 模型
demo/            端到端演示脚本与 HTTP 请求样例
tests/           图算法单元测试 + 接口级测试（临时库隔离）
docker-compose.yml / Dockerfile
```
