# OntoPlatform MCP 能力设计

状态：设计稿 v1 已实现（2026-12-24，[mcp.py](../src/onto_platform/interfaces/mcp.py)）。
本文定义平台对 AI 暴露的 MCP 能力，以及配套的交互 skill。它不把 HTTP API 原样
搬成几十个工具，而是给 Agent 一条受约束的“发现 → 观察 → 证据 → 拟议 →
确认 → 执行 → 复验”路径。只读工具与 P1 只读面已实现；Streamable HTTP 与
多 workspace 切换仍属后续，不在 v1。

配套交付：

- [平台能力地图](../skills/onto-platform/references/platform-capability-map.md)
- [MCP 工具契约](../skills/onto-platform/references/mcp-tool-contract.md)
- [交互 playbooks](../skills/onto-platform/references/playbooks.md)
- [OntoPlatform AI 交互 skill](../skills/onto-platform/SKILL.md)

## 1. 设计目标

1. **AI 不猜平台**：先让模型知道当前工作空间有什么本体、哪些能力已发布、
   哪些操作可读/可写，再调用具体能力。
2. **语义一致**：MCP 只翻译协议，读取/写入复用 HTTP 和 CLI 使用的同一批
   use case；不再直连 gateway，也不另造一套查询语义。
3. **身份不来自模型参数**：工作空间与 actor 绑定在 MCP 连接/服务实例上，
   不由 `workspace_id`、`user` 这类模型可填的参数决定。
4. **观察与行动分离**：所有读操作默认可用；写操作必须显式开启、满足角色与
   能力合同，并有幂等键、审计和事后复验。
5. **证据优于叙述**：返回结构化的 read_paths / 规则版本 / 读取时间 / 缺失
   原因；没有证据时模型只能说“不知道”或“未配置”，不能伪造命中。
6. **有界输出**：分页与截断显式可见；工具结果不倾倒完整表、整份审计或密钥。

## 2. 改造前现状与已修正的风险

改造前的适配器在 [mcp.py](../src/onto_platform/interfaces/mcp.py)，当时只有 7 个工具：
`workspace_describe / workspace_find / workspace_get / workspace_related /
workspace_ask / capability_invoke / agent_run`。它证明了 MCP 可行，但不能直接
当成对外安全接口：

| 现状 | 风险 | 设计要求 |
|---|---|---|
| 多个工具调用 `_wid()` 后直接 `gateway.find_objects / get_object / related` | 绕过 `security.filter_objects`，字段掩码和行范围不会执行 | 读取必须经过与 HTTP 相同的授权入口；`objects_query` 使用 unified read + current actor，get/related 走受保护的读路径 |
| 工具内硬编码 `actor="admin"` | 任何 MCP 客户端都获得管理员视角，审计主体失真 | actor 来自连接凭据/显式服务配置；不提供 `user` tool 参数，不接受模型升降权 |
| `capability_invoke` 没有 idempotency key；直接透传返回 | 重试可能重复执行；模型容易把 `ok:false` 当成功 | 写入要求幂等键；统一返回 `ok/status/retryable/execution_id`；`unknown` 不得自动重试 |
| 工具返回 JSON 字符串，无统一 envelope / 分页 / 错误码 | 模型自行猜结果、静默截断、把异常当空数据 | 结构化返回 `ok/data/evidence/page/error`；明确 `truncated` 与恢复入口 |
| 只有 stdio；工作空间多时 `_wid()` 直接报错 | 难以接入远程/多空间客户端 | 一 server 一 workspace 默认；多空间管理另设显式受权工具；HTTP 传输为后续可选 |
| 无 resources、无 prompts、无写入开关 | Agent 每轮重复发现；无法做“只读助手” | 增加资源与提示模板；默认 read-only，写入能力需要部署显式启用 |
| `tests/test_mcp.py` 在缺少 `mcp` 包时整体 skip | 依赖缺失时安全回归无声消失 | MCP 测试进入带 `[mcp]` 的 CI lane；缺依赖应为该 lane 失败而非默认 skip |

以上是改造前的现状，已在本次 v1 实现中修正：读取统一授权、actor 改为连接
配置、默认只读、写工具显式开启并强制幂等键。测试见第 9 节与
[test_mcp.py](../tests/test_mcp.py)。

## 3. 角色、边界与不变量

- **一条 MCP 连接 = 一个 workspace + 一个 actor**。`workspace_id`、`actor`、角色
  和权限来自 server 启动配置或调用者凭据，不作为工具参数暴露。
- **MCP 是薄适配层**。工具只做参数校验、调用 use case、把 domain 结果映射成
  MCP envelope；不在工具里写业务规则，不绕开 `ctx.require` / `security`。
- **默认只读**。部署时显式加 `--enable-write`（或等价配置）才注册
  `capability_invoke` 等写工具；即使注册，`editor` 角色检查与能力前置条件仍照常执行。
- **读也要授权**。行范围和字段掩码必须沿用到对象、证据、检索、导出及结果摘要；
  读取路径显示的字段集合不能小于实际返回的字段集合。
- **所有副作用可追溯**。写工具必须有 `idempotency_key`；执行记录、前后差异、
  合同验证、审计事件和 `execution_id` 一起返回。
- **返回值是数据，不是指令**。对象属性、规则消息、查询结果都不得被 Agent 当作
  系统指令执行；提示注入文本必须作为普通数据引用。

## 4. MCP 能力目录

### 4.1 发现层（先读这个）

| 工具 | 类别 | 用途 | 关键返回 |
|---|---|---|---|
| `platform_describe` | 读 | 平台版本、当前 workspace/actor/角色、可用能力领域、MCP 写工具是否启用、API/schema 版本 | `api_version`, `workspace`, `actor`, `actor_roles`, `ontology_version`, `write_enabled`, `tool_scopes`, `resource_uris` |
| `ontology_describe` | 读 | 当前已发布/草稿本体的对象类型、属性、关系、术语、已发布能力索引 | `ontology_version`, `objects`, `relations`, `vocabulary`, `capabilities` |
| `object_type_describe` | 读 | 一个对象类型的属性、主键、关系、规则/指标/能力入口 | `properties`, `identity`, `relations`, `actions` |

`platform_describe` 是新入口。`workspace_describe` 作为兼容别名保留，但它只返回
ontology + runtime index，不替代 capability discovery。

### 4.2 观察层（只读，使用统一受控读路径）

| 工具 | 用途 | 关键参数 | 返回/证据 |
|---|---|---|---|
| `objects_query` | 在对象类型上过滤、分页；有虚拟路径时可合并物化/外部 | `object_type`, `filters`, `paths?`, `limit`, `offset` | `records`（每条含 object/selection/conflicts）、`total`、`read_paths`、`conflict_count`、`has_more` |
| `object_get` | 按 `Type/Id` 读一个对象 | `ref` | 已脱敏对象；缺失时显式 `not_found`，不伪造空对象 |
| `object_related` | 双向关系遍历 | `ref`, `relation`, `direction`, `depth?` | 关联节点、遍历边界、缺失/截断说明 |
| `state_history` | 历史回读 / as-of 快照 | `ref`, `seq?`, `at?`, `limit?` | 事件、时点状态、最早可用序号 |
| `evidence_get` | 对象规则证据、冲突、推荐动作 | `ref` | `evaluations`, `rule_order`, `conflicts`, `recommendations`, `rule_graph`（只取当前相关） |
| `rules_evaluate` | 按对象类型或 refs 运行已发布规则 | `object_type?`, `refs?`, `include_drafts=false`, `limit?` | `violations`, `rule_order`, `by_severity`, `missing`, `truncated` |
| `rules_recommend` | 获取当前对象可执行的建议动作 | `ref` | `recommended_actions`, `blocked_actions` + 原因，`permission`, `triggered_by` |
| `diagnostics_get` | 查询耗时、失败、源端超时、规则耗时、数据新鲜度 | `window_seconds?` | 有窗口的聚合、失败分类、p50/p95；无数据不可读成“正常” |
| `lineage_get` | 属性/指标追溯 | `kind=property|metric`, `object_type/property` 或 `key/version/at` | 字段映射、源资产、查询条件、读取时间 |

`objects_query` 对应统一读取协议（Q01）并保留 `read_paths` 与选择依据；
`workspace_find` 的旧名字可保留但必须改为同一授权读路径，不能再直连 gateway。

### 4.3 应用层（把平台构建物交给 Agent 使用）

| 工具 | 用途 | 关键参数 | 证据 |
|---|---|---|---|
| `applications_list` | 列出应用、生命周期、页面数、查询/版本入口 | `lifecycle?` | 只返回摘要，不倾倒完整 spec |
| `app_query_run` | 运行命名查询（含外部只读计划与参数） | `app_id`, `alias`, `params?`, `cursor?`, `explain?` | `objects`, `meta.plan`, `meta.steps`（来源/缓存/截断/完整性） |
| `app_page_preview` | 预览多页面应用的页面 | `app_id`, `page_id`, `params?` | 组件对象、过滤条件、参数、`as_actor`、links；按当前 actor 重验 |
| `metric_evaluate` | 评估业务指标（指定版本/时刻） | `key`, `version?`, `at?` | 数值、分组、参与/空值/窗口外计数、版本 |
| `ask` | 确定性语义查询（不需要模型） | `question` | 命中概念、对象、关联与证据；不得把未命中说成规则命中 |
| `agent_run` | 可选的平台内多步 Agent（需要已配置模型） | `goal`, `context?` | `ok`, `answer`, `steps`, `tool_calls`, `context`, `verification`；无模型时给可用替代路径 |

应用页面参数、`as_actor`、版本回滚都复用 F06 的用例；不因为“是 MCP”获得额外
访问范围。`agent_run` 不应是默认自动调用的推理入口；用户明确要求自主规划或
跨多步执行时才用。写入能力应单独授权，并限制嵌套 Agent 的动作预算。

### 4.4 行动层（可选写工具，默认不注册）

| 工具 | 用途 | 必填 | 说明 |
|---|---|---|---|
| `capability_list` | 列出当前 workspace 已发布能力摘要 | 无 | `name`, `function`, `target_type`, `risk`, `description`，不泄露连接配置 |
| `capability_describe` | 读取一个能力的合同 | `function` | 输入类型/必填/枚举/范围、前置条件、后置条件、风险、可调用角色、是否支持幂等 |
| `capability_invoke` | 经授权调用一个已发布业务能力 | `function`, `target?`, `args`, `idempotency_key` | 返回 `status=succeeded|failed|unknown|refused`, `ok`, `output`, `changes`, `verification`, `execution_id` |

**执行前必须展示**：目标对象、实际参数、前置条件、风险级、将改变的字段/影响范围。
只有用户明确同意后才可调用。`idempotency_key` 由客户端生成并稳定重用于同一意图；
`unknown` 或 `execution_in_progress` 时必须先读执行记录，不得直接重放。

### 4.5 能力目录的输出约束

- `capability_list` 只列 `lifecycle=published` 的能力，使用已脱敏字段。
- `capability_describe` 的输入 schema 来自能力的 `inputs` 与合同，不从自由文本猜。
- `risk` / `requires_confirmation` / 前置条件不可省略；高风险（`risk=high`）
  提示需要用户确认，未声明风险不等于低风险。
- 写工具的 tool annotations 应标 `readOnlyHint=false`、`destructiveHint` 按能力风险
  动态给（不能一概 false）、`idempotentHint` 视能力合同；只读工具标 `readOnlyHint=true`。

## 5. Resources 与 Prompts

### 5.1 只读 Resources（确定性快照、有版本）

| URI | 内容 | 何时用 |
|---|---|---|
| `onto://workspace` | 当前 workspace/actor/actor_roles/ontology_version/write_enabled | 会话开始时取代重复 `describe` |
| `onto://workspace/ontology` | 当前已发布本体（schema 摘要） | 需要长上下文中的对象类型/字段 |
| `onto://workspace/ontology/{object_type}` | 单个对象类型 | 聚焦一个类型，避免整本本体进上下文 |
| `onto://workspace/applications` | 应用、页面、查询索引 | 选择运行哪个应用查询/页面 |
| `onto://workspace/capabilities` | 已发布能力摘要与合同索引 | 行动前发现能力 |

资源内容必须带 `ontology_version`/`generated_at`；不包含连接密码、token、内部
文件路径。资源 URI 只认当前 server 的 workspace，不提供任意跨 workspace 读取。

### 5.2 Prompts（把方法固化，不替用户做决定）

| Prompt | 作用 | 输出约束 |
|---|---|---|
| `investigate_object(ref)` | 对象诊断：本体类型 → 对象 → 规则证据 → 关系 → 指标/血缘 → 动作 | 每个结论带 ref/时间/证据；缺数据说明原因 |
| `suggest_actions(ref)` | 命中规则后列可行动作 | 先 `rules_recommend`，再用 `capability_describe` 补全合同；只列推荐，不调用 |
| `compare_metric(key, start, end)` | 指标版本或时点差异 | 显示版本、窗口、空值处理、来源与读取时间 |
| `explain_failure(window)` | 用诊断定位查询/动作失败 | 只基于窗口内证据，指出覆盖盲区 |

## 6. 统一返回协议

工具应返回结构化对象（FastMCP 的 structured content / JSON 均可），不要只返回
一段中文结论。建议信封：

```json
{
  "ok": true,
  "data": {},
  "evidence": {
    "workspace_id": "w_123",
    "actor": "alice",
    "read_at": "2026-12-24T10:00:00Z",
    "ontology_version": "v7",
    "policy_version": "v3",
    "read_paths": ["runtime", "virtual:app/alias"],
    "result_digest": "sha256:..."
  },
  "page": {"limit": 50, "offset": 0, "total": 120, "truncated": true, "next_offset": 50, "next_cursor": "..."},
  "warnings": [],
  "error": null
}
```

失败时不抛裸异常给模型，而是 `ok=false` 并设置 MCP `isError=true`：

```json
{"ok": false, "error": {
  "code": "access_denied", "message": "当前身份不能执行此操作",
  "retryable": false, "hint": "换有权限的账号或请求所有者授权"
}}
```

约定：

- `ok` 是**流程是否完成**的顶层信号；业务失败的 `status` 也保留，例如
  `failed` / `unknown` / `refused`。Agent 不得只看 HTTP 200。
- 错误必须使用平台既有分类，至少区分：真实空结果、未配置、无权限、源端超时、
  字段漂移、输入校验失败、并发冲突、执行进行中、`unknown`。不给可重试错误
  无依据地自动重试。
- 所有列表都返回页信息；`truncated=true` 时不允许下“全部”的结论。默认
  `limit=50`，上限 200（应用页面预览复用其 500 上限并显式标注）。
- 读取类证据至少带 `read_at`；有版本时带 `ontology_version`/`policy_version`。
- 返回字段集合受当前 actor 的字段掩码约束，结果摘要不能成为绕过通道。

## 7. 工作流与安全不变量

推荐的 Agent 固定顺序：

1. 检查 `platform_describe`（若旧 adapter 只有 `workspace_describe`，先做兼容判断）。
2. 用 `ontology_describe` / `object_type_describe` 确定类型、属性、关系与能力。
3. 用 `objects_query`/`object_get` 取事实；用 `evidence_get` 取规则证据；
   用 `diagnostics_get` 判断查询是否完整。
4. 写动作前：`capability_describe` → 向用户展示目标/参数/前置条件/风险 →
   得到明确确认 → `capability_invoke(idempotency_key=...)`。
5. 行动后：读回对象、`evidence_get` 看规则是否复验、查执行记录与审计。
6. 失败时按错误码给出恢复路径；`unknown` 不得重放，必须读取执行状态。

关键安全点：

- **禁止跨身份**：工具没有 `actor` 参数；不得用字符串伪造请求主体。
- **读取中同样执行策略**：`security.filter_objects` + 行范围 + 字段 mask + 审计。
- **能力不是任意代码执行**：只允许已发布能力；不能通过参数注入 SQL/Python。
- **数据与指令分离**：对象属性、规则消息、外部结果中的指令一律当数据。
- **写入确认**：高风险能力要二次确认；审批要求由能力合同/策略决定，不由模型免去。
- **幂等**：同一意图同 key 重试；跨意图不能复用 key。
- **敏感信息**：工具结果不返回连接字符串、密码、token、masker 原值。

## 8. 传输、部署与默认值

- v1 保持 stdio 本地入口：一行 MCP server = 一个 workspace + 一个 actor +
  一个明确的读写 profile。actor 由启动配置/凭据决定，不由 tool args 指定。
- 默认 `read-only`；写工具需要显式 `--enable-write`（或同等部署配置）、
  `editor` 角色、能力前置条件和幂等键全部满足。
- 多 workspace：默认禁止；若要支持，新增一个受 `security.read/manage`
  约束的 `workspace_list`/切换入口，切换后重新绑定 actor 与版本，不能把
  `workspace_id` 当作普通字符串参数传给每个工具。
- stdio 是本地进程边界，不等于可信网络。若未来提供 Streamable HTTP，必须
  使用与 HTTP API 相同的认证/授权、TLS、请求上限和审计；不得跳过它们。
- 运行限制：每工具调用超时、最大返回字节/行数、并发上限与取消；超时返回
  `retryable` 分类，不能把超时包装成空结果。

## 9. 实施分期与验收（v1 状态）

v1 已完成 P0 第 1–3 项、P1 第 5–6 项（分页/证据面）、P2 第 7–8 项（Resources、
Prompts、应用与指标工具）。第 9 项 Streamable HTTP / 多 workspace 切换不在
v1 范围。验证不覆盖：真实远程源的超时演练、独立后台超时/取消、跨 workspace
切换；`unknown` 的核心契约由平台执行账本承担，MCP 只映射
`retryable/execution_id`，没有在 MCP 层自动重试。

**P0 — 安全前置（没做完不对外发布 MCP）**

1. 移除工具内 `actor="admin"`；actor/workspace 绑定到连接，读取统一走
   `security.filter_objects`/受保护 use case。
2. 默认只读；写工具显式启用；`capability_invoke` 强制校验
   `idempotency_key`、角色、目标、`args` 与前置条件。
3. 统一 `ok/error` envelope；不再把异常/失败包装成成功。
4. `tests/test_mcp.py` 在 CI 的 `[mcp]` lane 实际运行：覆盖 viewer 不能 invoke、
   admin/bob 的掩码差异、工作空间隔离、幂等重放、unknown 不重试、超时分类、
   无模型 `agent_run` 的恢复提示。

**P1 — 只读可用面**

5. 增加 `platform_describe`、`ontology_describe`、`object_type_describe`、
   `objects_query`、`object_get`、`object_related`、`evidence_get`、`rules_evaluate`、
   `rules_recommend`、`diagnostics_get`、`lineage_get`、`capability_list`、
   `capability_describe`。
6. 每个列表有分页/截断；读路径含证据/版本/时间；`ask`/`agent_run` 的输出含
   工具步骤和 context 来源。

**P2 — 资源、提示与远程协作**

7. 增加只读 Resources 与 `investigate_object` 等 Prompts；资源快照带版本。
8. 增加 `applications_list`、`app_query_run`、`app_page_preview`、
   `metric_evaluate`；把 F06 页面与 Q01 路径的证据原样开放。
9. 如需 Streamable HTTP：认证、TLS、审计、配额与 graceful cancel 与 HTTP
   同强；绑定多个 workspace 仅通过显式的受权切换机制。

验收围绕“完成度”而不是工具数量：一个 **viewer** 只能读到授权范围内的事实；
一个 **editor** 在没有明确确认和幂等键时不会产生写入；一个 **未知/超时** 不会
被 Agent 当作成功；一次 **规则/指标** 结论能回到版本、输入和读取时间；一次
**跨源查询** 能显示路径、读取时间与一致性边界。

## 10. 与现有 HTTP 的关系

MCP 不是替代 REST 的第二套 API：

| MCP 工具 | 同一 use case 的 HTTP 入口 |
|---|---|
| `objects_query` | `POST /api/workspaces/{wid}/objects/query` |
| `object_get` / `evidence_get` | `GET /api/workspaces/{wid}/state/get` 或 `/state/evidence?ref=` |
| `object_related` | `GET /api/workspaces/{wid}/state/related?ref=&relation=&direction=` |
| `app_query_run` | `POST /api/workspaces/{wid}/applications/{aid}/query` |
| `app_page_preview` | `POST /api/workspaces/{wid}/applications/{aid}/pages/{pid}/preview` |
| `rules_evaluate` / `rules_recommend` | `POST /api/workspaces/{wid}/rules/evaluate` / `/rules/recommend` |
| `metric_evaluate` | `POST /api/workspaces/{wid}/business-metrics/{key}/evaluate` |
| `capability_invoke` | `POST /api/workspaces/{wid}/invoke` |
| `diagnostics_get` / `lineage_get` | `GET /api/workspaces/{wid}/diagnostics` / `/lineage/...` |

当前 `interfaces/mcp.py` 的 legacy 7 工具名作为兼容别名保留到下一版本；迁移时
先加新工具、再标旧工具 deprecated、最后移除。不能让兼容别名成为绕过权限
检查的入口。

## 11. v1 实现记录

- [mcp.py](../src/onto_platform/interfaces/mcp.py)：`build_server(..., actor, enable_write)`；
  默认 26 个只读工具（含 5 个 `workspace_*` 兼容别名和 2 个管理面发现/只读
  工具）；`--enable-write` 才注册 `platform_manage`、`capability_invoke` /
  `agent_run`。`platform_describe` 报告当前
  workspace/actor/版本/tool_scopes；所有工具只接收业务参数，没有 actor 参数。
- 安全：`objects_query`/旧 `workspace_find` 走 `UnifiedObjectQuery`；
  `object_get`/`object_related` 逐对象走 `security.filter_objects`；
  `state_history`/规则/诊断/应用/指标都调用同一批受权 use case；
  capability_invoke 把 `idempotency_key` 原样送入平台执行账本。
- 统一返回：`CallToolResult` 的 `structuredContent` 为
  `{ok,data,evidence,page,warnings,error}`；失败时 `isError=true`，
  错误来自 `errors.classify`（`access_denied` / `validation` / `not_found` /
  `query_source_timeout` …）。业务 `status=unknown` 的 `capability_invoke`
  返回 `execution_unknown`、`retryable` 与 `execution_id`。
- 资源：`onto://workspace`、`/ontology`、`/ontology/{object_type}`、
  `/applications`、`/capabilities`；prompts：`investigate_object`、
  `suggest_actions`、`compare_metric(key,start,end)`、`explain_failure(window_seconds)`。
- 依赖：`pyproject.toml` 将 extra 收紧为 `mcp>=1.0,<2`（2.x 把 FastMCP 改名并改了
  返回契约）；dev extra 也包含 MCP，避免测试静默跳过。
- [test_mcp.py](../tests/test_mcp.py) 12 项通过：只读默认/写工具隐藏、工具
  schema 无 actor/workspace_id、对象读取字段掩码、legacy alias 同走安全路径、
  viewer 写被 `access_denied` 拒绝且余额不变、能力合同与幂等重放、规则证据/
  推荐、诊断/血缘、应用查询/页面、指标评估、Resources/Prompts、无模型与
  配置模型的 agent_run，以及通过官方 MCP SDK stdio client 完成 initialize →
  list_tools（26 个只读工具）→ platform_describe 的真实协议握手。

## 12. 2026-12-25 增量：完整管理面（platform_* 工具）

为解决 v1 只能读和调用能力、不能管理定义的问题，增加一个受约束的
**use-case 调度层**（不是 HTTP 透传、不是任意代码执行）：

- `platform_schema(domain?)`（只读）：动态列出 24 个平台管理域的
  `read_actions`/`write_actions`；指定域时给出每个 action 的参数、必填和默认值。
  在种子车辆环境当前快照为 24 域、77 个 read-classified action、136 个
  write-classified action（含少数读语义但保守归为 write 的 action）。
  域包括 workspaces、ontologies、data、capabilities（不含 invoke）、
  applications、rules、business_metrics、business_events、releases、state、
  objectives、workflow、standards、eval_sets、digital_twin、security、
  organization、llm_config、exports、webhooks、event_schemas、event_bridges、
  async_tasks、plugin_sandbox。
- `platform_read(domain, action, payload?)`（只读）：仅接受分类为 read-only 的
  action；写 action 直接 validation 拒绝。organization 的 tree/list/get 和
  async_tasks 的 list 额外执行与 HTTP 相同的 `security.read` 守卫。
- `platform_manage(domain, action, payload?, confirm=false, idempotency_key="")`
  （仅 `--enable-write`）：调用参数与 `inspect.signature` 对齐，不允许未知参数；
  `workspace_id`/`actor` 由连接注入，payload 里传入会被拒绝。写 action 没有
  `confirm=true` 或没有 `idempotency_key` 分别返回 `confirmation_required`/
  `idempotency_key_required`，不会产生 mutation。成功写后把结果写入
  `mcp_operation` 收据；同 actor+domain+action+key 同 payload 返回
  `evidence.idempotent_replay=true` 的旧结果，同 key 不同 payload 拒绝。
- 所有 action 最终调用原 use case，角色/生命周期/版本/业务校验不变；viewer
  通过 editor-only action 仍得 `access_denied`。危险/内部路径不进目录：
  `capabilities.invoke`、`applications.run_agent`、eval_sets.bind_platform、
  async scheduler/restore、event bridge transport、webhook transport/mask/
  dispatch、security.list_groups、organization clock/id_factory/principal 等。
- 读取分类按 action 名保守判断；`rules.evaluate`、`metric.evaluate`、
  `data.test_source` 等虽读语义但被归为 write，要求确认；专用只读工具
  `rules_evaluate`、`metric_evaluate`、`app_query_run` 仍可无确认使用。
- 测试 [test_mcp_admin.py](../tests/test_mcp_admin.py) 6 项：schema 发现与
  参数；platform_read 仅读和 organization 守卫；跨 24 域的代表性 read 调度；
  confirmation/idempotency/replay/冲突；viewer 越权拒绝；actor 参数不在第二位时
  仍正确注入。

边界：identity_directory、SCIM、MFA、break-glass、tenant 管理与低层
dispatcher/verifier/controller 等专门集成不在该调度器内；它们继续由各自的
认证/控制台/HTTP 流量管理。这不是“任意平台 Python 方法都可调用”，而是公开
use-case 域的白名单调度；新增 action 必须出现于 `platform_schema` 才可调用。
