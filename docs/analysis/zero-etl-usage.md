# Zero-ETL 只读查询使用说明

[设计背景](zero-etl-integration.md) · [执行计划](../../src/onto_platform/application/semantic_query.py) · [示例](../../examples/highway_settlement/zero_etl.py) · [测试](../../tests/test_zero_etl.py)

## 本地运行

在仓库根目录执行。若已安装 ontoRK，可省去相邻源码路径。

```bash
export PYTHONPATH=src:../ontoRK/src
python3 examples/highway_settlement/zero_etl.py
python3 -m pytest tests/test_zero_etl.py -q
```

样例创建临时平台、两个独立 SQLite 源和只读路网样例资产，发布 7 类对象和 6 个关系，无需运行投影。正常输出为 P001、P006 均一致。加上 `--dir ./trace-demo` 可在新目录保留 platform.db、passes.db 和 splits.db。不要移动源库，绑定使用绝对路径。

使用脚本打印的工作空间 ID 和应用 ID，在另一个进程重查。

```bash
python3 -m onto_platform.interfaces.cli --db trace-demo/platform.db --workspace "$WID" \
  app run-query "$AID" trace_pass --param plate=鲁A12345 \
  --param start=2026-11-01 --param end=2026-11-05
```

加 `--explain` 只编译计划，`--cursor P001` 从该主键之后读取。使用 `app read-plan "$AID" trace_pass` 查看配置，附加 `--file spec.json` 发布文件中的 spec 本体。文件内容为 null 时解除绑定。

## 控制台与 HTTP

1. 在数据源页面登记两个只读资产。SQLite 连接使用 path，资产 config 使用 {"table":"passes"} 或 {"table":"splits"}。已有导入资产可同时保留 query，虚拟读取只使用 table。只读数据源的测试请使用查询入口，导入预览走旧 fetch 协议。
2. 发布本体。创建应用命名查询 trace_pass，根类型 PassRecord，展开 split_of，方向 in。该关系从 SplitResult 指向 PassRecord。
3. 工作空间所有者点击「绑定外部数据」。根对象选择 passes，主键填 pid，勾选 plate、ts、fee。反向关系 split_of 选择 splits，主键填 id，勾选 pass_id、amount。关联键选择左侧对象主键和右侧 pass_id。
4. 添加三个参数，plate 对应 plate 等于，start 对应 ts 大于等于，end 对应 ts 小于。开启日期区间限制，填写允许读取的账号，点击「校验并发布」。后续可用「管理绑定」修改或解除配置。下方 JSON 示例适用于 API，若用高级编辑器只填写 spec 的值。
5. 从工作台选择通行记录，点击「验证外部查询」。填写车牌和起止日期，选择「查看计划」或「执行查询」。结果区显示各源数量、耗时、追踪号和截断提示。
6. 在查询旁点「生成视图」，填写视图标识并保存。打开视图时复用同一参数表单。若绑定允许 Agent 访问，可在草稿应用的参数窗口选择「用于智能体」，检查目标中包含的参数后再保存。只有在允许把这些数据交给模型时才启用该选项。

### 对象工作台与业务动作

从「工作台」按名称或属性搜索已发布对象，点击关系可切换到另一端。对象工作台展示已有的投影、外部查询、能力与视图。投影条目代表配置存在，外部查询条目代表已绑定，运行状态需要单独验证。

对于需要执行动作的实例，从「接入数据」选择可导入资产，在「新建映射」选择对象、主键和字段，确认映射后执行同步。从「去对象实例核对」进入对象详情，点击「选择业务动作」。执行抽屉会带入实例引用，核对目标与输入后再执行。也可从已发布能力点击「挂载到应用」。仅外部读取的记录不会提供本体实例的编辑和执行入口。

HTTP 前缀为 `/api/workspaces/{wid}/applications/{aid}`。沿用平台身份验证。向 `POST /read-plan` 发送下列 JSON。省略 spec 表示查看，显式传 null 表示切回 Kernel。已有查询不会自动启用外部读取。

```json
{
  "alias": "trace_pass",
  "spec": {
    "readers": ["admin"],
    "allow_agent": false,
    "limit": 50,
    "max_related": 500,
    "timeout_ms": 3000,
    "cache_seconds": 0,
    "params": {"plate":"plate","start":"ts__gte","end":"ts__lt"},
    "window": {"start":"start","end":"end","days":31},
    "root": {
      "source_id":"A","asset":"passes","object_type":"PassRecord","id_field":"pid",
      "fields":[
        {"source_field":"plate","property":"plate"},
        {"source_field":"ts","property":"ts"},
        {"source_field":"fee","property":"fee"}
      ]
    },
    "joins": {
      "split_of": {
        "local":"$id","remote":"pass_id",
        "target":{
          "source_id":"B","asset":"splits","object_type":"SplitResult","id_field":"id",
          "fields":[
            {"source_field":"pass_id","property":"pass_id"},
            {"source_field":"amount","property":"amount"}
          ]
        }
      }
    }
  }
}
```

向 `POST /query` 发送以下内容。可选字段 explain 为布尔值，cursor 使用上页 meta.next_cursor 原值。翻页期间保持参数、绑定和源端批次稳定。

```json
{"alias":"trace_pass","params":{"plate":"鲁A12345","start":"2026-11-01","end":"2026-11-05"}}
```

- params 是严格必填白名单，表达式使用本体属性及 eq、gt、gte、lt、lte。window 约束同一字段的左闭右开日期区间，使用 YYYY-MM-DD 和一致的时区。映射的 filter 使用已映射的源列做强制等值过滤，和应用固定过滤、请求参数取交集。
- 每个展开关系一次批量查键，最多 8 个一跳关系。主键需唯一、非空、类型稳定且支持排序，两侧关联键类型一致。根查询最多 500 条，每个展开上限 2000 条。按主键升序多查 1 行判断是否截断。meta.complete 为 false 时不可据此核对总额，关联截断需缩小范围。源端水位及跨库快照一致性由业务系统另行提供。
- 读者同时需工作空间 viewer 权限、readers 明确授权及各对象的读取权限。行范围不符或关联键被遮蔽时拒绝查询。Agent 另需 allow_agent=true，工具名 named_query，参数为 app_id、alias、params。启用前确认允许将相应字段发送给模型并写入 Agent 运行记录。
- 缓存默认关闭。cache_seconds 取 0 至 300，按进程、工作空间、读者、版本和查询条件隔离，最多 128 个扫描页。命中时重新鉴权，步骤返回 cache_hit 与原读取时间。敏感或实时核对请保持关闭。进程内最多并发执行 8 个外部计划。远程超时还需在服务端配置查询资源限制。
- 本体、命名查询或数据源声明变化后需重新发布。发布覆盖当前别名配置，旧版 spec 请自行纳入版本管理。断源、未授权、配置漂移时不会自动回退。普通 Projection、规则和写入仍使用 Kernel。

## 外部服务

REST 资产使用 {"path":"/passes","protocol":"scan-v1"}。服务端接收 GET 参数 scan，其 JSON 包含 columns、predicates（三元组数组）、order_by 和 limit。返回 {"complete":true,"rows":[]}，complete 表示已按请求完整执行到 limit。支持零行探测、等值、范围、in 和主键排序。网关应关闭敏感参数日志。响应限制 4 MiB。

MySQL、Trino 可用 `python3 -m pip install -e '.[external]'` 安装可选驱动。Elasticsearch 使用标准库 HTTP。服务进程通过环境变量 ONTO_QUERY_PROFILES 获取 JSON，示例如下。应用数据源 config 仅填写 {"profile":"fees"}。连接需要只读权限，禁止在前端填入密码。

```json
{
  "fees":{"workspace_id":"W","kind":"mysql","connection":{"host":"mysql.internal","user":"reader","database":"fees"}},
  "warehouse":{"workspace_id":"W","kind":"trino","connection":{"host":"trino.internal","port":8443,"http_scheme":"https","user":"reader"}},
  "logs":{"workspace_id":"W","kind":"elasticsearch","connection":{"base_url":"https://es.internal","test_index":"events"}}
}
```

资产 table 对应表、受控视图或索引。Trino 支持 catalog.schema.table，可将复杂联邦逻辑放入只读视图。ES 使用 term、terms、range 和可排序的唯一业务字段。SQL 视图应将 DECIMAL 金额转换为整数分并在本体声明单位。远程连接器只支持命名读取，未开放全量导入。部署时还需验证驱动、TLS、索引映射及真实源端限额。

## 外部对象详情与智能视图

从「对象实例 → 查询外部对象」或「智能视图 → 外部只读查询」选择已绑定的应用查询。工作空间只有外部绑定时，智能视图默认显示外部入口。也可以从应用查询行直接进入智能视图。不同空间的查询不可混用。

1. 选择 `trace_pass`，输入 `plate=鲁A12345`、`start=2026-11-01`、`end=2026-11-05`。预期有 P001、P006 两条主记录。切换主记录可查看各自的三条清分明细。
2. 选择 `route`，使用相同参数。展开 `enters` 对应的入口门架，再展开 `has_gantry` 查看所属路段。两条记录共用门架 G-A1，下一跳只需批查一次。
3. 展开「读取来源与执行计划」，查看各次扫描的读取时间、缓存、排序字段、限制、筛选运算符、行数、截断与追踪号。标题区域的统计和规则证据属于标注的焦点及本页同组记录，切换下方明细仅浏览本页数据。点击「刷新当前页」重新请求，缓存策略仍按绑定执行。

`POST /api/workspaces/{wid}/smart-ui/compile` 的外部读取示例如下。先读取 `GET /api/workspaces/{wid}/query-catalog`，从同一条已授权的计划取得应用、别名及版本。分页时将上一次的 `query.meta.next_cursor` 放入 `external_query.cursor`。

```json
{
  "question": "对象与关联明细",
  "roles": ["viewer"],
  "external_query": {
    "app_id": "替换为目录中的 app_id",
    "alias": "trace_pass",
    "revision": "替换为目录中的 revision",
    "params": {"plate":"鲁A12345","start":"2026-11-01","end":"2026-11-05"}
  }
}
```

返回 `query`、`compiled`、`bundle`。零行时保留查询元数据，后两者为 null。绑定被解除或版本变化时拒绝旧请求。外部视图不生成写操作。编译和对象明细消费同一批已授权行，多个源仍是独立读取。

### 配置多跳

在应用「管理绑定」里先配置应用查询声明的第一跳，再用「继续展开」选择下一层，填写目标映射和两侧关联键。每条后续边在上一级的 `joins` 中按关系名声明，并指定 `direction` 为 `in` 或 `out`。完整样例见 [bind_route](../../examples/highway_settlement/zero_etl.py)。每个计划最多 8 条边，每条路径最多 3 跳，拒绝后续边回到祖先类型。每一跳只使用上一跳已授权的键，受同一个超时预算和各边行数上限约束。返回的 `expand[].path` 记录从根到当前边的完整关系路径。多跳配置只能由绑定发布者指定。

## 已知边界

此版本提供按键批查和现有 Projection 物化。已支持显式配置的多跳批查。尚无自动成本优化、自动生成物化任务、自动路径发现、跨源事务快照或通用业务对账引擎。示例对账仅处理单币种、有效且不重复的封闭批次。真实冲正、重复、未完成批次必须按业务规则单独处理。
