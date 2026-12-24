# G04 性能与容量实测记录

测量时间：2026-12-24（本机临时世界）。环境：Python 3.13.5，macOS 27.2.1 arm64，
10 个逻辑 CPU。原始数据见 [g04-performance-measurement.json](g04-performance-measurement.json)。

## 测量方法

```bash
export PYTHONPATH=.:src:../ontoRK/src
python3 tests/manual/g04_performance_probe.py
```

脚本只在内存与临时目录内重建世界，不改运行时外部数据，不依赖网络。

| 场景 | 数据形状 | 观测 |
|---|---|---|
| 大对象集合 | 运行时 Vehicle 5002 条；gateway.find_objects + security.filter_objects | 5 次平均 26.58 ms、p95 31.09 ms；批量写入 5000 条用时 2913.86 ms |
| 多跳外部查询 | SQLite passes 新增 1000 行，root limit 100；passes→gantries→sections 3 步、展开 101 条链接 | 3 次冷读平均 3.50 ms、p95 4.14 ms |
| 读计划缓存 | 同一多跳查询 cache_seconds=30，冷/热各 1 次 | 冷 3.00 ms → 热 2.60 ms；热读 3/3 步 cache_hit=true（小数据的热收益有限，主要证据是命中标记） |
| 并发 | 8 个 worker 并发 16 次同一多跳查询（cache_seconds=0） | 16/16 成功；平均 44.30 ms、p95 57.02 ms |
| 资源 | 单次多跳查询 tracemalloc | 峰值 358,131 bytes；进程 rusage maxrss 约 72 MB（包含整个测试进程与已构造世界） |
| 物化一致性 | 种子工作世界 2 条 Vehicle：Projection 物化读与同源外部查询 | type/id/properties 完全相等，运行 2/2、虚拟 2/2；外部结果指纹 sha256:0639b… |

## 由实测制定的策略

1. **路径/成本选择**：本地宽扫描 5002 条约 26.6 ms（p95 31 ms），而 3 步多跳
   小结果冷读约 3.5 ms。因此默认不因为“物化”二字就强制走运行时：宽扫描/重复读
   且可接受快照陈旧时优先运行时物化；窄过滤、要求读取时新鲜时仍走源端下推的
   `ReadPlans`（Q03 的 filter/sort/aggregate 与 Q01 的 merge 结果都要在计划中标活动
   数与选择依据）。
2. **缓存**：`cache_seconds` 仍默认 0。只对重复的只读外部查询设置 30–300 秒，并
   依赖既有的 actor/绑定版本/过滤条件/权限重鉴权隔离；命中时保留 read_at 与
   cache_hit，写入/发布变更使版本或指纹变化后不复用旧页。实测只证明 3 步均命中，
   小数据热读只有约 0.4 ms 收益；大响应应将缓存作为延迟保险而不是提高 fresh 语义。
3. **自动物化**：只在同一外部读计划被重复请求、且允许数据陈旧的场景考虑物化。
   粗算门槛：`重复次数 × 单次外部延迟 > 回填成本 + 可容忍陈旧度`；用实测 5000
   条回填约 2914 ms、单次约 3.5 ms 计，约需 800+ 次重复调用才值得（具体按数据集
   替换成本重算）。触发物化时必须核对物化前后同一业务主键的类型/属性/引用一致
   （本轮种子世界已为 true），仍未自动创建 Projection 或后台调度，策略由调用者/
   运维显式执行。

**边界**：这是单机内存/临时 SQLite 实验室数据，不是并发 SLA、真实远程源或持续
压测结果；没有验证进程重启后缓存、分布式并发、磁盘缓存或 GPU/网络延迟。G03 的
真实 MySQL/Trino/Elasticsearch/REST 连接环境仍待验证。
