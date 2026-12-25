# 高速清分结算样例（examples/highway_settlement）

一个可复现的**高速通行费清分与运营单位结算**业务实例，用来演示 OntoPlatform
从「建模 → 发布 → 数据 → 投影 → 能力 → 应用 → 智能 → 治理」的完整链路。

> 与 `examples/toll`（收费站通行/收费）不同，本样例聚焦 **清分（把通行费按
> 里程×费率拆给路段所属运营单位）** 与 **结算（按运营单位汇总结算单）**。

另见 [Zero-ETL 双源实时查询](../../docs/analysis/zero-etl-usage.md)，直接运行 `python examples/highway_settlement/zero_etl.py`。

## 快速开始

```bash
# 写入控制台共用的库（.onto/platform.db），随后在控制台可见
python examples/highway_settlement/demo.py

# 不落盘，内存平台跑完即释放（离线验证）
python examples/highway_settlement/demo.py --memory

# 指定库
python examples/highway_settlement/demo.py --db /tmp/hs.db
```

跑完后打开控制台 `http://127.0.0.1:8100/`，选择工作空间「高速清分结算」。

## 本体（7 对象 / 6 关系 / 13 术语）

| 对象 | 含义 | 关键属性 |
|---|---|---|
| `Operator` | 运营单位（清分/结算主体） | name, region, last_report |
| `Section` | 收费路段 | name, operator_id, length_km, rate_per_km |
| `Gantry` | ETC 门架 | name, section_id |
| `Vehicle` | 车辆 | type, owner_type |
| `PassRecord` | 通行记录 | plate, entry_gantry, exit_gantry, fee, ts |
| `SplitResult` | 清分结果 | pass_id, section_id, operator_id, amount, basis |
| `Settlement` | 结算单 | operator_id, period, payable, receivable, net_amount, status |

关系：`has_section`（运营单位→路段）、`has_gantry`（路段→门架）、`enters` /
`exits`（通行记录→门架）、`split_of`（清分→通行）、`settles`（结算单→运营单位）。

## 数据（固定、可复现）

| 类型 | 数量 | 说明 |
|---|---|---|
| Operator | 3 | 山东高速集团有限公司 / 山东交通投资集团有限公司 / 青岛高速集团有限公司 |
| Section | 5 | 各路段长度、费率不同 |
| Gantry | 10 | 每路段 2 个门架 |
| Vehicle | 5 | 客车/货车 |
| PassRecord | 8 | 每条经过 1–3 个路段 |
| SplitResult | 17 | 按「里程×费率」预生成，**sum(split)=fee** |
| Settlement | 3 | 每运营单位一张 2026-11 结算单 |

**账实一致**：通行费合计 = 清分合计 = **244.5**；按运营单位：
山东高速集团有限公司 payable=90.0、山东交通投资集团有限公司 payable=121.5、
青岛高速集团有限公司 payable=33.0。

样本字段按业务语义补充了说明、单位、枚举和类型：`ts` 是 `datetime`（含时分秒），
车牌采用标准七位号牌格式，运营单位使用工商登记全称，里程/费率/金额带单位与
非负约束。数据仍是固定、可复现的演示样本，不会连接真实收费系统。

## 演示了什么

1. **workspace**：建「高速清分结算」工作空间，admin=owner / settlement=editor / auditor=viewer；
2. **ontology**：7 对象 / 6 关系 / 13 术语，validate 通过后 publish 成 Kernel Schema；
3. **data**：static 数据源装入 7 类资产；
4. **projection**：7 个对象映射 + 6 个关系映射；投影后对象/关系边计数打印；
5. **capability**：
   - `Settlement.settle`（python）：净额 = 应付 − 应收，写回 `net_amount` 与 `status=settled`；
   - `Operator.settlement_scan`（workflow）：反查运营单位结算单、计数、写报告；
6. **application**：清分结算看板（结算单列表 / 待结算 / 某运营单位清分明细）+ 挂载能力 → publish → 查询；
7. **intelligence**：`ask` 命中术语「运营单位 / 待结算 / 结算单」，返回运行时状态与关联对象；
8. **governance**：非成员调用被拒（AccessDeniedError）、改已发布本体被拒、审计留痕。

## 实测输出（关键行）

```
对象计数   Operator=3 · Section=5 · Gantry=10 · Vehicle=5 · PassRecord=8 · SplitResult=17 · Settlement=3
通行费合计 244.5 = 清分合计 244.5 （一致）
结算单（运行时）OP-JT: payable=121.5 net=121.5 status=settled
             · OP-QD: payable=33.0 net=0 status=pending
             · OP-SD: payable=90.0 net=0 status=pending
```

## 用 API 验证

```bash
curl "http://127.0.0.1:8100/api/workspaces"                                  # 找「高速清分结算」的 id
curl "http://127.0.0.1:8100/api/workspaces/<wid>/state/find?type=Settlement"
curl "http://127.0.0.1:8100/api/workspaces/<wid>/state/find?type=SplitResult&operator_id=OP-JT"
```

## 边界

- 只写 `examples/highway_settlement/`，不改 `src/`、`tests/`、`frontend/`；
- 清分结果由脚本按「里程×费率」**预生成**（平台的能力只能写回已存在对象，不能新建对象）；
  `settle` 能力演示的是**有界变更**：写回净额与状态；
- 默认写入 `.onto/platform.db`，与控制台共用；重复执行会新建一个同名工作空间（旧的不变）。
