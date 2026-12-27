# 下一版本实施日志

当前验收范围与复现步骤见[完整性修复记录](completeness-review.md)。历史工单勾选不代表已满足发布门禁。

## 2026-12-25 · Round 1 · M01.2 能力注册与兼容

状态：M01.2-A/B/C 完成；AI-01 仍等待 M01.1 能力盘点与全量登记。

实现：

- `application/capability_catalog.py`：`CapabilityCatalog` 服务（`publish/get/list/describe/versions`）。
- 版本化 `capability_catalog` / `capability_catalog_version` 文档；整批校验后事务内原子切换。
- 条目契约：稳定 id、版本、名称、描述、反例、前置条件、权限、风险 R0–R5、输入/输出 Schema、示例、错误、幂等性、验证器；可选 aliases/dependencies/surfaces/replaced_by/metadata。
- 拒绝重复 id/alias、未知依赖、自引用、旧 id 无 alias 的破坏性改名/删除、旧 alias 丢失、把旧 alias 复用为新 id；旧版本仍可读取，`describe` 对 alias 返回解析结果与弃用提示。
- 由同一 entry 生成表单描述、工具摘要和示例投影（`entry_views`）。
- HTTP：`GET /api/workspaces/{wid}/capability-catalog[?version=]`、`/versions`、`/describe/{id}`；`POST /capability-catalog/publish`。
- MCP：新增 `capability_catalog` 管理域（`platform_schema` 可发现；publish 走确认+幂等管理流程）。

验证：

- `PYTHONPATH=.:src:../ontoRK/src python3 -m pytest -q tests/test_capability_catalog.py tests/test_capability_catalog_mcp.py tests/test_capability.py tests/test_mcp_admin.py` → 26 passed。
- 全量后端 `pytest -q -rs` → 1499 passed, 3 skipped。
- 重启主 API 后 8100：`GET /api/workspaces/cef04aaed58b/capability-catalog?user=admin` → 200，空目录 `catalog_version=null`。

下一步：M01.1 能力盘点（从 routes/buttons/usecases/MCP/assistant/SDK 导出覆盖与差异报告），随后 M10.1 冻结行业样本。

## 2026-12-25 · Round 2 · M01.1 能力盘点

状态：M01.1-A/B/C 完成（基线盘点；529 个 gap 保留在报告中待逐项归并）。

实现：

- `application/capability_inventory.py`：`scan_capability_inventory(platform)` + `diff_inventory(base, revision)`。
- 来源：24+ 管理域 usecase、MCP tool 注册、内部 Agent 工具别名、API 路由直接调用、前端 `<button>/<Btn>`、SDK 目录。
- 旧 MCP 名 `workspace_describe/workspace_find/workspace_get/workspace_related/workspace_ask` 与内部 Agent 工具名合入 canonical 条目，不重复计数。
- 条目字段：business_id、kind(read/write/internal)、aliases、surfaces(channel/identifier/source/line/read_only)、discoverable/callable/completable/verified/controlled_alternative。
- 未映射按钮、未知 data-capability、无匹配入口的路由和缺失 SDK 均进入 gaps 保留原始 source/line。
- 前端参考按钮标注：StateBrowser「查询」→ objects_query；TypeDesigner「保存对象」→ ontologies.upsert_object。
- HTTP：GET `/capability-inventory`、GET `/capability-inventory/contract`、POST `/capability-inventory/diff`。
- 未新增 MCP 管理域（避免暴露 scan/root 文件系统路径；后续需要时只暴露无参数只读快照）。

验证：

- 新增 `tests/test_capability_inventory.py` 4 项；定向 inventory/catalog 12 passed。
- 全量后端 **1503 passed, 3 skipped**；前端 **22 files / 130 passed** + build pass。
- 重启 8100 后 capability-inventory 200：242 entries / 568 surfaces / 529 gaps；by_channel: assistant_tool 254、usecase 218、route 94、ui_button 2。
- 差额清单：486 unmapped_ui_button、42 unmapped_route、1 missing_channel(sdk)；属刻意暴露的待归并基线，不做静默忽略。

下一步：M10.1 冻结行业样本（B0 最后一项），然后进入 B1 契约/校验/执行层。

## 2026-12-25 · Round 3 · M10.1 行业样本

状态：M10.1-A/B/C 完成；B0 批次四项目（M01.1、M01.2、M10.1）均已有交付证据。

实现：

- `application/industry_fixtures.py`：三行业固定样本 `industry.highway_toll`、`industry.finance_lease`、`industry.equipment_maintenance`。
- 每个样本固定角色（reviewer=editor、auditor=viewer）、as_of/time window、对象类型/关系/记录/关系边、规则、处置能力、清理 recipe。
- 独立 oracle：对象查询期望（高速窗口 4 行、分组 甲1100000/乙1000000/丙1200000、行 S3-04 在右开边界排除）、规则命中（高速 S3-02/S4-03；租赁 C-002；设备 DEV-001）、处置前后状态、审计员预期拒绝。
- `platform.fixtures.freeze(...)` 返回 content-addressed manifest_ref；manifest 持久化到 raw repo 的 `industry_fixture_manifest`（评测产物，避免租户 scope 固定），含 input_digest、oracle_digest、input_snapshot_counts；新 revision 不覆盖旧报告。
- `platform.fixtures.verify(...)` 实际装载 isolate workspace，依次跑 unified_objects 查询、rules.evaluate 命中、capability invoke 状态变更、viewer 拒绝（AccessDeniedError），最后 reset+delete 清理。
- 设备样本从现有通用设备示例补齐为独立设备运维行业样本；融资租赁/设备运维 JSON 中无车牌、收费站、通行、Vehicle、TollRecord 泄漏。

验证：

- 新增 `tests/test_industry_fixtures.py` 6 项通过（freeze immutability、契约、三个行业、高速窗口 oracle）。
- 实跑：`platform.fixtures.verify` 对三行业均 `passed=True`，清理均 reset/deleted。
- 下一步：进入 B1 公共层（M01.3–4、M09.1–2、M02.2，启动 M10.4）；先核对 B1 的第一批约束与现有执行账本/审计/授权基础。

## 2026-12-25 · Round 4 · M01.3 能力预检 + M01.4 执行与收据

状态：M01.3-A/B/C 与 M01.4-A/B/C 完成。

实现：

- `domain/capability/model.py`：`CapabilityInput` 可选元数据 `unit`、`default/default_source`、`mutually_exclusive`；旧 `to_dict` 形状保持（新键仅在声明时出现），默认值 schema/调用校验与运行前补齐统一；互斥字段在预览和调用都拒绝。
- `application/capability_validation.py`：`ValidateCapability`，`capability.validate(id,input,resource_version,target)` 返回 issues、normalized_input、defaults、units、missing_fields、fixes、changes、affected_resources、preview_ref、ready/read_only；每条 issue 含 path/field/code/retryable/fixes。默认来源 `capability_input` 或 target property default；`process` 摘要覆盖规范化输入+target state+capability resource_version，存 `capability_preview`，不改 capability。
- `capability_resource_version`（definition 内容摘要）；`InvokeCapability` 新增 `expected_version`，不匹配抛 `ConcurrencyConflictError`；API `POST /capabilities/{id}/validate`，`POST /invoke` 接受 expected_version/resource_version；MCP `capability_invoke` 同步可选 expected_version，capabilities.validate 可由 platform_read 只读发现。
- 内置 `object_type.create` 预检适配：重名对象路径 `input.name` 拒；未知字段路径 `input.<key>`。无 capability 行也能给出现有 ontology 的语义校验。
- `application/execution_inspection.py`：`platform.executions.inspect` 标准化执行收据，保留旧输出字段并追加 execution_id/status/changes/verification/next_actions/receipt_ref；缺失收据 `found=false,status=unknown,ok=false`，不写账。
- `ExecutionLedger` 幂等键现在绑定 actor+workspace+function+target+args digest；主体不符、动作/目标/载荷摘要不符拒绝。`execution.inspect_by_key` 按 actor+workspace+action+key 查询，payload digest 冲突 validation。未知/失败/复验失败给出对账或修复 next_actions，禁止自动重写。
- API `GET /executions/{id}/inspect`；MCP admin domain `executions`（inspect/inspect_by_key/describe）加入只读域。

验证：

- 新增 `tests/test_capability_validation.py` 4 项、`tests/test_execution_inspection.py` 5 项；前后定向回归 14+33+37 passed。
- 全量后端 **1518 passed, 3 skipped**。
- 场景：写后断网重放同键余额只变化一次；body digest conflict/不同主体冲突拒绝；复验失败时 make_audited_invoker 返回 ok=false 且 inspect next_action=verify_failed。

下一步：B1 继续 M09.1/M09.2（策略决策与审批消费）以及 M02.2（上下文解析），随后启动 M10.4。

## 2026-12-25 · Round 5 · M09.1 组织与授权

状态：M09.1-A/B/C 完成。

实现：

- 新增 `application/security/policy_check.py`：`platform.policy = PolicyCheck(ctx, security_service)`。
- `policy.check(subject_ref, resource_ref, operation, attributes?)` 返回 `decision`、`allow`、`constraints`（row_scope/field_masks/outbound/obligations）、`policy_version`、`policy_id`、`subject`、`resource`、`policy_source`。资源/租户/工作空间全部服务器解析，主体支持 user/service/agent/platform_admin。
- 默认拒绝未声明 operation；未知 subject kind 或空 operation/resource 返回 validation；active policy 异常时 fail-closed 返回 deny，不泄漏权限。
- `policy.effective(subject_ref)` 展示 principal、直接与继承角色、组织属性、groups、空间、client external 状态、actions（conditional 标注）、scopes、policy_version。服务客户端绑定通过 `subject_type=service` 生效，与同名 user 完全隔离（`security.service.roles_for(..., kind=...)`）。
- `agent:<id>@<caller>` 复用 `agent_principal`，on_behalf_of=caller，角色不超过调用者；为后续 M03.2 交接作用域交集保留 on_behalf_of/client 信息。
- HTTP：`POST /policy/check`、`POST /policy/effective`、`GET /policy/effective`，以及 `/security/policy/*` 命名空间别名。

验证：

- 新增 `tests/test_policy_check.py` 4 项通过：接口契约、默认拒绝、有效授权视图/服务客户端/代理不增益、字段遮罩+行范围约束、HTTP 两个命名空间。
- 既有安全/身份/租户/过期令牌回归 82 passed；全量后端 **1522 passed, 3 skipped**。
- 跨租户引用、字段遮罩与行范围仍由现有 PEP/PDP/ScopedRepository 测试覆盖（`tests/test_security.py`、`test_security_identity.py`、`test_security_integration.py`、`test_security_enterprise.py`）。

下一步：B1 的 M09.2 审批消费与 R0–R5 分级；之后 M02.2 上下文解析，进入 M10.4 发布门禁。

## 2026-12-25 · Round 6 · M09.2 风险与审批

状态：M09.2-A/B/C 完成。

实现：

- 新增 `application/security/approval.py`：`ApprovalService`，挂接 `platform.approvals` 与 `platform.approval`。
- `RISK_POLICIES` 明确定义 R0–R5：R0 定义/帮助、R1 查询/分析（行字段策略与预算）、R2 草稿/视图、R3 发布/改规则（预览+确认）、R4 删除/资金（独立审批+强确认+幂等+复验）、R5 权限/凭据（受控管理，AI 不可直接执行）。
- `approval.request(preview_ref, risk_tier?, ttl_seconds?)`：低等级返回 required=false；`request` 校验 preview 的有效性、未过期和 capability version；风险级别只能由 `security.manage` 提升、不能降级；批准绑定 requester、preview_ref、capability_id、function、target、resource_version、input_digest、raw args fingerprint、target_state_digest、expires_at。
- R3：`confirm` 仅允许 requester 对 pending_confirmation 确认；R4：`decide` 仅允许非 requester editor 对 pending_approval 审批；R5：request 可进入 controlled_management 状态，但 decide/consume 不允许直接执行。
- `approval.consume(preview_ref, approval_ref, execution_id)`：验证 preview/版本/目标/参数摘要/主体/expiry/状态；用 `ctx.load_versioned` + 事务 + `save_versioned` 原子占用；写 `approval_decision`；同 execution 重读返回同一 `decision_ref`，异 execution 拒绝；布尔 approval_ref 拒绝。输出要求已有 execution ledger 记录以绑定参数摘要。
- HTTP：`POST /approvals/request`、`/approvals/{ref}/confirm`、`/approvals/{ref}/decide`、`/approvals/consume`，以及 `/security/approvals/*` 别名。
- 扩展 capability preview：记录 `raw_input`、`input_digest`、`risk_tier`，供审批绑定和回放。

验证：

- 新增 `tests/test_approval.py` 5 项：R0–R5 策略、R3 requester confirm、R4 self approve 拒绝、R3 换参拒绝、R4 过期拒绝、R5 controlled management、布尔 confirmation 拒绝、同 execution replay、异 execution 拒绝、HTTP 闭环。
- 定向 approval/validation/inspection 14 passed；全量后端 **1527 passed, 3 skipped**。
- 业务状态未被失败消费写入；批准/决定均有 audit 事件。

下一步：B1 最后一项 M02.2（context.resolve），然后进入 M10.4 发布门禁。

## 2026-12-25 · Round 7 · M02.2 上下文与消歧

状态：M02.2-A/B/C 完成。B1 公共层所列 M01.3–4、M09.1–2、M02.2 均已完成。

实现：

- 新增 `application/context_service.py`：`ContextService`，挂接 `platform.context` 与 `platform.contexts`。
- `context.resolve(task_id, focus_refs[], filters, timezone=, selection=)`：保存 task_id/workspace_ref；按可见对象解析显式 `Type/Id`、裸 id 或显示名；同名多候选返回 `state=needs_disambiguation, choices[]`，`query_submitted=false`，`read` 在未消歧前拒绝。
- C1：记录 focus/focus_refs、规范化 filters、timezone、selection/choices、version；context_ref 绑定 version，每次 resolve 新版本；旧 context_ref get/read 抛 `ConcurrencyConflictError`（迟到旧页丢弃）。
- 时间窗口：支持显式 ISO `from/to` 或 `relative=last_month`（30 天），带时区归一，输出 `[from,to)` 与 `boundary=left_closed_right_open`。
- C2：`context.semantics`/`get(include_semantics=true)` 按需返回焦点对象类型属性语义；C3/C4：`context.read` 返回紧凑证据摘要，支持 cursor/limit 分页（最大 100），并复用当前 viewer 授权/行字段过滤。
- 撤权：读取时重新 `ctx.require(...viewer)`，移除成员后旧 context_ref 无法解析。
- HTTP：`POST /context/resolve`、`/context/get`、`/context/read` 及 `/contexts/*` 别名。

验证：

- 新增 `tests/test_context_service.py` 4 项通过：同名站点歧义、选择后最近一月窗口/对象 ID/旧版本拒绝、语义与摘要分页、撤权拒绝、HTTP。
- 定向 context/approval/validation 13 passed。
- 下一步：B1 收官，进入 B2/M10.4（先做 M10.4 发布门禁）。

## 2026-12-25 · Round 8 · M10.4 发布门禁（A/C 完成，B 部分完成）

状态：M10.4-A 契约与 M10.4-C 验收完成；M10.4-B 的 gate 后端完成，但 CI 定时矩阵/回退演练自动核对待 M10.2/M10.3 接入。

实现：

- 新增 `application/release_gate.py`：`ReleaseGate`，挂接 `platform.gate`。
- `gate.check(workspace_id, actor, manifest_ref, reports[], thresholds=None)`：要求冻结 manifest（industry_fixture_manifest/eval_manifest/release_gate_manifest），返回 decision(pass|block)、allow、failures、unverified、checks、coverage、gate_ref。
- 校验：报告 manifest_ref/digest/revision 与 manifest 一致；报告 status/failures；generated_at/expires_at 与 max_report_age_seconds；spec 阈值 min/max/equals；metric numerator/denominator（缺分母 unverified）；按 required_capabilities / coverage.required-covered 生成 coverage diff，missing 即阻断。
- 缺数据显式 unverified（不绿）；默认阈值来自总计划发布指标（能力可发现、核心契约/MCP/参数校验覆盖、AI 伪成功、越权阻断、高风险未授权、恢复成功率、回退 drills）。
- `gate.get`/`gate.history` 可追溯同一 manifest 的修复前后 gate_ref；检查结果与 audit 同事务保存。
- HTTP：`POST /gate/check`、`/gate/get`、`/gate/history`。

验证：

- 新增 `tests/test_release_gate.py` 6 项：默认阈值满报告通过；核心能力遗漏阻断、修复后同 manifest 通过；越权/伪成功阻断；缺分母、版本不一致、过期、缺新鲜度均阻断；viewer 权限；HTTP。
- 全量后端 **1537 passed, 3 skipped**。
- 已有 `.github/workflows/ci.yml` 提交/PR 跑全量 `pytest -q` 和前端 `npm run build`（契约、权限、变更模块测试均在其中）；定时跨入口/浏览器/模型矩阵、回退演练自动核对未接完。

下一步：B2 先补 M02.1 工作空间与导航，再推进 M03 外部接入/任务编排；M10.4-B 在 M10.2/M10.3 后补齐。

## 2026-12-25 · Round 9 · M02.1 工作空间与导航

状态：M02.1-A/B/C 完成。

实现：

- 新增 `application/workspace_navigation.py`：`OpenWorkspace`；挂接 `platform.workspaces.open`，并增加 `platform.workspace` 单数别名。
- `workspace.open(workspace_id, actor, space_ref=None, route=None)`：返回六组（工作台/数据/本体/探索/应用/治理）的 `allowed_routes`、`groups`、规范化 `route`（包含 group_label/deep_link/params）、`return_to`、`task[]`、`quick_actions`、`cache_epoch`。
- 支持 route id、alias（objects/runtime/permissions 等）、hash 深链接 `#/w/<wid>/<route>?params`；跨空间深链接/错 space_ref 抛 AccessDenied；未知路由 validation。
- 路由按当前安全服务逐项判定权限；security 路由要求 security.read；无权限路由不会出现在 allowed_routes，直接打开会 AccessDenied。
- `tasks[]` 来自真实 `todo`（ListTodos open）：保留 status/blocker/detail/application_id/metric，next_action 根据 application_id 指向应用目标页或运行页；不依赖假数据。
- HTTP：`POST /api/workspaces/{wid}/open` 与 `/workspace/open`。
- 前端：nav.tsx 分组改为六类；Workbench 增加常用入口（接入数据/创建本体/探索数据/构建应用）；CommandPalette 在 wid 切换时清空搜索并重置选中；api.ts 增加 openWorkspace 类型定义。
- 现有 store 的 wid 变更已清空 runtime/completeness/confirm/ai 状态，App 按 wid key 重挂载 Workbench，旧任务不残留。

验证：

- 新增 `tests/test_workspace_navigation.py` 5 项：分组/quick_actions/cache_epoch、深链接/别名/返回位置、真实 todo task、权限过滤/跨空间/未知路由、HTTP。
- 全量后端 **1542 passed, 3 skipped**；前端 **22 files / 130 tests** + type/build pass。
- 前端导航与首页常用入口在 build 后可用。

下一步：B2 继续 M03.1–M03.4（外部接入与任务编排），或按计划推进 M02.3/M02.4。

## 2026-12-25 · Round 10 · M03.1 MCP 与 REST

状态：M03.1-A/B/C 完成。

实现：

- 新增 `application/channel_usecases.py`：`ChannelInvocation`，挂接 `platform.channel` 与 `platform.channels`。
- `channel.invoke(capability_id, payload, preview_ref?, write=False, channel=)` 返回 schema/channel/capability_id/resolved/read_only/execution_id/status/ok/receipt_ref/result。
- 语义读路由映射：objects.query、object.get、ontology.describe、object.type.describe、capability.list、capability.describe、rules.evaluate、capability.validate、execution.inspect、execution.inspect_by_key、policy.check、context.resolve、workspace.open、gate.check。旧 MCP 名称（objects_query/workspace_find/objects_get 等）经 ALIASES 映射。
- 已发布 capability 支持 id、完整 function 名或 key 解析；capability_catalog metadata 可提供 capability_id/function 映射。
- 默认只读：写 capability 直接调用抛 AccessDenied；`write=True` 必须提供非空 idempotency_key；写路径仍走 InvokeCapability 的统一校验、授权、执行账本和复验；channel payload 的 actor/user/workspace_id/client/tenant 覆盖被 ValidationError 拒绝。
- `preview_ref` 可传：检查预览存在、无 issues、function 匹配、raw_input 与 args 一致，否则拒绝。
- HTTP：`POST /api/workspaces/{wid}/channel/invoke`、`/channel/describe`。
- 读路径复用 unified_objects / ontology / capabilities / rules 等原有用例，不复制业务分支；同权对象集合一致，字段掩码由统一安全边界继承。

验证：

- 新增 `tests/test_channel_invoke.py` 5 项：语义读取与 alias/底层结果一致、默认只读、写前校验与幂等 replay、preview 绑定、身份覆盖拒绝、channel/REST 同权对象及掩码一致、HTTP。
- 全量后端 **1547 passed, 3 skipped**。
- 已有 `tests/test_mcp.py::test_objects_and_legacy_aliases_respect_actor_masks` 与 `tests/test_security.py::test_ask_answer_is_composed_only_from_masked_rows` 作为 MCP/助手一致性与掩码回归证据。

下一步：B2 继续 M03.2（SDK/handoff）或 M03.3（任务 resume）；按 README 的 B2 顺序继续。

## 2026-12-25 · Round 11 · M03.2 Python 与 TypeScript SDK

状态：M03.2-A/B/C 完成。

实现：

- 新增 `application/task_handoff.py`：`TaskHandoffService`，挂接 `platform.tasks` / `platform.task`，MCP admin domain `tasks`。
- `task.handoff(task_id, delegate_ref, scope, expires_at) -> grant_ref`：支持 user/service/agent/platform_admin delegate ref；scope 支持 task.read/evidence.read/input.write/task.resume/task.cancel（可别名）；expiry 校验；仅任务 owner 或 security.manage 可签发。
- grant 为约束引用，不是 bearer：每个操作仍执行 delegate 当前 workspace 角色检查 + grant scope/expiry/revoke/task 绑定的交集；撤权/过期/身份不符/缺少 scope 均拒绝。
- grant 生命周期：get_grant、get_progress、get_evidence、submit_input、resume、revoke；audit 记录 handoff/revoked/task.input；版本化 input 合并。
- `resume` 校验 checkpoint_version，补丁仅允许 focus_refs/selection/filters/timezone，调用 context.resolve 生成新 context 版本，并保持原 owner 为原任务 owner（不允许委托改变身份）；真实工作流步骤恢复由 M03.3 继续。
- 新增 HTTP：POST /task/handoff、/task/revoke、/task/{id}/input、/task/{id}/resume；GET /task/{id}/progress、/task/{id}/evidence、/task/grant/{grant_ref}。
- Python SDK：`sdk/python/onto_sdk`（无外部依赖）：OntoClient、TaskReference、PageIterator、错误分类、timeout polling、channel invoke、validate、inspect；context.start_task、handoff/revoke。
- TypeScript SDK：`sdk/typescript`（typed errors、PageIterator、TaskReference、timeout polling、channel/validate/inspect），tsc build 产出 dist。
- 交接示例：`examples/handoff/python_owner.py`、`examples/handoff/typescript_delegate.ts`；只传 task/grant ref，不传聊天记录。
- ContextService.resolve 增加可选 owner 参数，默认 actor，用于委托恢复时保留任务 owner。

验证：

- 新增 `tests/test_task_handoff.py` 5 项：scope/revoke/expiry/role 交集、input/resume/version conflict、Python SDK HTTP 交接与撤权、MCP platform_read 校验同一 progress、Node 运行 TypeScript SDK 读取同一 state/version/evidence；Python SDK 和 TypeScript 编译通过。
- 全量后端 **1552 passed, 3 skipped**；TypeScript SDK `tsc --noEmit` 与 build 通过。

下一步：B2 继续 M03.3 工作流与异步任务（真实 checkpoint/依赖/取消/补偿），再 M03.4 标准模板。

## 2026-12-25 · Round 12 · M03.3 工作流与异步任务

状态：M03.3-A/B/C 完成。

实现：

- 新增 `application/task_workflow.py`：`TaskWorkflowService`，挂接 `platform.task_workflow` 与 `platform.task_runs`，MCP 管理域 `task_runs`。
- `start(workspace_id, actor, task_id, steps, inputs)`：每个 step 支持 id、depends_on、kind（noop/approval/invoke/fail）、input_refs、payload、max_attempts、补偿动作；开始前做 DAG 校验，拒绝重复 id/未知依赖/循环。
- 持久化 `task_run`：steps/inputs/results/history/状态；每次 checkpoint 用 repo 版本号，`resume(..., checkpoint_version, patch)` 先比对版本，再条件领取一个 ready step。
- 状态：pending/ready/waiting_approval/running/succeeded/failed/cancelled；任务 active/waiting_approval/running/succeeded/failed/manual_required/cancelled。
- 重试：失败时 attempts 递增；小于 max_attempts 回到 ready，达到上限后失败并触发补偿。
- 补偿：对已成功且有 compensation 的步骤逆序执行；补偿失败 -> manual_required，保留原 steps results、失败证据与 history；成功补偿标记 compensation_status=succeeded。
- 取消：cancel 走版本检查；pending/ready/waiting 步骤标记 cancelled；已取消任务 resume 返回 cancelled 且不再派发；在途步骤晚到结果不覆盖取消。
- invoke 步骤经 `platform.channel.invoke(..., write=True)`，自动生成幂等键，仍走统一 capability 校验/授权/执行账本。
- HTTP：POST `/task-run/start`、`/task-run/{id}/resume`、`/task-run/{id}/cancel`；GET `/task-run/describe`、`/task-run/{id}`、`/task-run/{id}/progress`。
- 恢复：SQLite 重启后 task_run 从存储重建，等待批准任务保持停住；双客户端同版本 resume 只一成功、一 ConcurrencyConflictError，history 只出现一次 step.completed。

验证：

- 新增 `tests/test_task_workflow.py` 6 项：DAG/cycle 契约、input_refs/重试、并发领取/取消、真实 capability invoke、补偿失败 manual+原账、SQLite 重启等待批准与双客户端并发恢复。
- 全量后端 **1558 passed, 3 skipped**。

下一步：B2 收尾 M03.4 模板库（task.plan、十类标准模板、缺参/歧义/模型离线/错误工具调用回放）。

## 2026-12-25 · Round 13 · M03.4 模板库

状态：M03.4-A/B/C 完成（B2 的 M03 系列全部完成；B2 仍有 M02.3/4、M04.1–2、M05.1–3 待做）。

实现：

- 新增 `application/task_templates.py`：`TaskTemplateLibrary`，挂接 `platform.task_templates`，MCP 管理域 `task_templates`。
- 10 个标准模板：connect_data（接入数据）、create_ontology（创建本体）、configure_mapping（配置映射）、publish_ontology（发布本体）、query_objects（查询对象）、analyze_anomaly（分析异常）、build_dashboard（生成驾驶舱）、create_rule（创建规则）、execute_action（执行业务动作）、diagnose_repair（诊断修复）。
- 每模板定义 required/optional/example 与 3–6 个步骤；每步有 id/title/depends_on/checkpoint/manual_entry(label,route,deep_link)/input_keys/requires_model/requires_approval；发布/确认等高风险步骤 requires_approval。
- `TaskTemplateLibrary.plan(workspace, actor, template_id, inputs, context_ref)` -> plan_ref/plan_version/steps/missing/ambiguous/status；缺参 missing[]、歧义 ambiguous[]；plan_version 为模板/输入/context快照内容哈希。
- `instantiate(plan_ref, task_id)`：plan 与运行分离，ready 才能实例化；将 steps/metadata(plan_ref/template_id/input_digest/context_ref) 交给 M03.3 `task_workflow.start`。
- 输入变更失效：同模板同 context 重新 plan 时旧 plan 标 superseded/approvals_valid=false；调用 `task_workflow.invalidate_plan` 将旧 plan 实例任务标 plan_stale，approvals_valid=false，requires_approval steps approved=false；后续 resume 被拒绝，必须重规划。
- `replay(template_id, inputs, scenario)`：对十个模板逐一支持 normal/missing/ambiguous/offline/wrong_tool；输出 plan_version/status/missing/ambiguous/first_failure_step/manual_intervention（离线给 model_offline 手动入口，误选工具给 wrong_tool_selected 手动确认）。
- HTTP：GET `/task-templates`、`/task-templates/{id}`、`/task-templates/describe`、`/task-plan/{plan_ref}`；POST `/task-plan`、`/task-plan/instantiate`、`/task-plan/replay`。
- 所有模板步骤 manual_entry 都有旧路由 deep_link（例如 `#/w/<wid>/data`），可回到原页面；高风险步骤审批由 workflow 的 requires_approval 实现。

验证：

- 新增 `tests/test_task_templates.py` 5 项：模板目录/完整性、缺参与歧义 gate、10 模板 × 5 场景回放、输入变更 superseded/审批失效、HTTP plan/instantiate/replay。
- 全量后端 **1563 passed, 3 skipped**。

下一步：B2 继续 M02.3 能力推荐（或 M02.4 弱模型降级），然后 M04.1–2 / M05.1–3。

## 2026-12-25 · Round 14 · M02.3 能力推荐与接管

状态：M02.3-A/B/C 完成（Assistant.tsx 前端展示尚未接入，后端结构化结果已提供）。

实现：

- 新增 `application/capability_recommendation.py`：`CapabilityRecommendationService`，挂接 `platform.capability_search`，并把 `search/open_form/submit_form/execute` 挂到 `platform.capabilities`；channel 读路由 `capability.search` 也映射到同一服务。
- `search(workspace_id, actor, intent, context_ref?, cursor?, limit?)`：先过滤 published、`policy.check(... "capability.invoke")` 授权允许、context 当前对象类型匹配、CapabilityVerifier 前置条件（目标对象+无缺参时）；再按意图词重叠/直接命中、模板共有词、当前对象类型评分；无意图命中时回退到当前对象类型；首屏 limit 最大 8，cursor 为 offset 字符串；next_cursor/total。
- candidate 字段：capability_id/key/function/name/description/target_type/risk/score/reasons/authorized/constraints/precondition/missing_inputs/defaults/preview（含 preview_ref/affected_resources/issues）、understanding（task_id/context/focus/filters/time_window/timezone）、evidence、step_ref、form fields、manual_entry deep_link。
- 表单：`open_form` 持久化 step，`needs_input` 与 missing_inputs；`submit_form(step_ref, inputs)` 重新 validate，保持同 step_ref/task_id/context_ref，ready 时带 preview；context_ref 变旧会 ConcurrencyConflict；权限被撤回会 AccessDenied。
- 执行：`execute(step_ref, candidate_id, idempotency_key)` 先校验 candidate_id 必须等于推荐 step（误选工具抛 ValidationError 且不调用）；status 必须 ready；write=True 走 channel.invoke，更新 step executed/execution_id/result；幂等键仍进入执行账本。
- HTTP：POST `/capabilities/search`；GET `/capability-steps/{step_ref}`；POST `/capability-steps/{step_ref}/input`；POST `/capability-steps/{step_ref}/execute`。

验证：

- 新增 `tests/test_capability_recommendation.py` 5 项：仅相关两项+前置条件/authorization 过滤、8 项分页、表单补参同一步+误选不执行+真实执行余额变化、旧 context/撤权拒绝、HTTP roundtrip。
- 全量后端 **1568 passed, 3 skipped**。

下一步：M02.4 弱模型降级（或 M04.1 数据发现），继续 B2/B3。

补充：M02.3 搜索在无意图命中且无 context 时返回空候选（不再返回 0 分无关工具）；有 context 时回退到当前对象类型。补丁后定向 5 passed，全量 **1568 passed, 3 skipped**；API 重启验证 `/capabilities/search`：`intent=充值` 返回 0，`intent=结算` 返回 2 个真实相关能力。

## 2026-12-25 · Round 15 · M02.4 模型配置与降级

状态：M02.4-A/B/C 完成（模型路由作为 guard/fallback 层，具体生成入口需消费 route 结果）。

实现：

- 新增 `application/model_router.py`：`ModelRouter`，挂接 `platform.model` / `platform.models`，MCP models 管理域。
- 模型注册：provider/model/version/credential_ref/available/tool_support/context_window/max_output_tokens/cost_per_1k/priority；凭据仅接受 env:/vault:/secret:/ref: 引用，api_key/secret/token/password/authorization 原始字段拒绝；注册/改可用性需 settings.manage。
- `model.route(workspace_id, actor, task_id, policy_ref?, budget?, template_id?, failure?)`：按 priority 选择，检查 available、`policy.check`（agent.run，参数含 model/provider/policy_ref）、context_window/tokens、requires_tools/tool_support、max_cost/estimated_cost/cost_per_1k；通过返回 mode=model/reason=model_available；否则返回 template（有 fallback_template/template_id）或 manual，原因包括 model_unavailable/over_budget/context_window_too_small/tools_not_supported/format_error/offline/outbound_policy_denied/no_model_registered。
- 无模型/禁用模型时路由不调用 provider（测试中 monkeypatch llm_for 抛错）；fallback 带 manual_entry 深链接，不自动向其他 provider 发送数据。
- route_version 累加；上次 mode 非 model、本次 model 时返回 resumed_from_checkpoint=true、previous_mode；任务检查点记录留在 route_record。
- 审计 `model.routed` 仅记录 mode/reason/model_id/model_version/policy_ref/budget_keys，不记录 credential_ref、密钥、未授权 constraints/row 明细；register audit 仅安全元数据。
- HTTP：GET /models、/models/describe、/models/{id}；POST /models/register、/models/{id}/availability、/models/route。
- 关闭模型时 M03.4 connect_data 模板仍可 plan ready；模型恢复后同一 task route 从 checkpoint 恢复。日志不含密钥字符串（测试覆盖）。

验证：

- 新增 `tests/test_model_router.py` 5 项：凭据引用/原始密钥拒绝、禁用→模板/重启恢复、预算/工具/上下文/格式错误 fallback、策略拒绝与审计脱敏、HTTP 路由。
- 全量后端 **1573 passed, 3 skipped**。

下一步：B2/B3 继续 M04.1–2（数据发现/质量检查）与 M05.1–3。

## 2026-12-25 · Round 16 · M04.1 连接与发现

状态：M04.1-A/B/C 完成（SQLite/static/rest 实际发现；remote 外部连接依赖已声明资产/连接器）。

实现：

- 新增 `application/source_discovery.py`：`SourceDiscovery`，挂接 `platform.source` / `platform.source_discovery`，并挂接 `platform.data.discover`；HTTP `/sources/discover`、`/source/discover`、`/sources/describe`。
- `discover(workspace_id, actor, connection_ref, scope?, cursor?, limit?) -> snapshot_ref, assets[], denied_count, next_cursor...`；editor 权限；connection_ref 必须为现有 datasource。
- 配置检查：按 kind 要求 required config（static/sqlite/rest/remote profile）；原始 password/api_key/token/secret/header credential 拒绝；credential_ref 只允许 env:/vault:/secret:/ref:；scope 支持 null/'*'/list include/include+exclude/read_only/max_assets；read_only=false 拒绝。
- SQLite 只读 URI：sqlite_master table/view、PRAGMA table_info 列、primary key + unique 索引 keys、updated_at/modified_at/changed_at/last_modified 列和 MAX 值、sample SELECT LIMIT；static/rest 通用资产样本推断列/keys/updated_at。
- 显式采样 limit 1..100，truncated 标记；敏感字段（password/token/secret/api_key/authorization/phone/mobile/id_card/email/plate 等）统一 *** 脱敏。
- `snapshot_ref` 内容寻址（metadata 摘要），重复扫描同 metadata 同 ref，asset_id 稳定，去重后不新增重复资产；cursor `snapshot_ref|offset` 同一快照分页，scope/connection 不匹配拒绝。
- 部分资产拒绝：读取失败分类；permission denied 资产完全 omitted，只返回 denied_count（不返回名称）；其余资产继续；timeout 标 partial/timeout_count 并保留分页 cursor 可重试同快照；connection failure 单独返回 network/auth/credential 分类。
- 凭据过期（connector 报告 credential/expired）-> status=credential_expired、assets=[]、snapshot_ref=null、next_action=update_credential_ref；不返回密钥。
- audits source.discovered 仅 snapshot_ref/asset_count/denied_count/timeout_count。

验证：

- 新增 `tests/test_source_discovery.py` 5 项：static 分页/同快照/重复扫描/采样脱敏、SQLite 表列键时间+显式采样、部分拒读与 timeout、凭据过期提示、HTTP/cursor 校验。
- 全量后端 **1578 passed, 3 skipped**。

下一步：M04.2 画像与标准（profile.check、主键候选/联合键、标准 violations/coverage、修复建议）。

## 2026-12-25 · Round 17 · M04.2 画像与标准

状态：M04.2-A/B/C 完成。

实现：

- 新增 `application/data_profile.py`：`DataProfile`，挂接 `platform.profile` / `platform.data_profile` / `platform.data.profile_check`，HTTP `/profile/check`、`/profile/standards`、`/profile/reports`、`/profile/describe`，MCP profile 管理域。
- `profile.check(snapshot_ref, key_fields[], standard_ref?)`（viewer）读取 source_snapshot；返回 violations[]/coverage/report_ref/previous_report_ref/profiles/key_candidates/key_checks。
- 统计：null_counts、distinct_counts、enums（样本 distinct 值）、units（标准期望 vs 快照 observed）、time_distribution（ISO 8601 解析 min/max/invalid）、sample_size/total_rows/sample_limit/full_scope/read_status。
- 主键候选：非空唯一列 -> confirmed（全量）或 needs_full_check（抽样）；重复列进入 rejected_key_candidates；key_fields 单键/联合键检查；两行同流水号单键立即 blocked + duplicate_key violation；自动建议加入分类字段（如 site）组成联合键，重验 confirmed；重复值详情/建议。
- 标准：内置 generic/default/generic.v1；register_standard(editor) 支持 not_null/unique/enums/units/time_fields；未知标准 NotFound；字段级 fix：fill_or_clean/normalize_enum/declare_unit/normalize_time/add_key_field/rerun_full_scan。
- 抽样：若总行数>样本数或 read_status 非 readable -> full_scope=false，coverage.confirmation=pending_full_check；无重复也不能确认唯一性，产生 sample_only warning；只有全范围覆盖才 confirmed。coverage 保留 sample_rows/total_rows/columns_checked。
- `profile_report` 内容寻址持久化；previous_report_ref 指向前一份报告；reports(snapshot_ref) 返回历史；同一 snapshot 单键失败 → 联合键重验两份报告都保留。
- 验证覆盖：空值、唯一性、枚举、时间、单位、键候选、标准、联合键前后报告、抽样待确认、HTTP。

验证：

- 新增 `tests/test_data_profile.py` 4 项；全量后端 **1582 passed, 3 skipped**。

下一步：M04.3 虚拟读取与投影（binding.preview、pushdown/watermark、实时 vs 投影/超预算提示）。

## 2026-12-25 · Round 18 · M04.3 虚拟读取与投影

状态：M04.3-A/B/C 完成。

实现：

- 新增 `application/binding_preview.py`：`BindingPreview`，挂接 `platform.binding` / `platform.binding_preview` / `platform.data.binding_preview`，HTTP `/binding/preview`、`/bindings/preview`、`/binding/describe`，MCP binding 管理域。
- `binding.preview(workspace_id, actor, binding_ref, filters?, budget?, sort?, aggregate?)`（viewer）。
- binding_ref 解析：read_plan id、app_id:alias、projection id、projection:<id>；live binding 要求 actor 在 spec.readers；使用 `reader_for(source, asset)` 及 connector.capabilities 决定 pushdown。
- pushdown[] 描述 filter/sort/pagination/aggregate 的 source/local/none 位置与原因；本地 fallback 支持过滤、排序、count/sum/avg/min/max 聚合；get_id/property->source_field 映射，未知属性/操作数验证；超预算前置 `status=budget_exceeded, executed=false, rows=[]`；预算字段 max_rows/limit/max_scan_rows/timeout_ms/max_bytes。
- live 模式 `live=true, realtime=true, mode=live`，返回 rows/row_count、`watermark=sha256(rows)`、read_at/refreshed_at、lineage（app_id/alias/revision/source_id/source_kind/asset/object_type/fields）；源数据更新后立即读到新行且 watermark 变化。
- projection 模式 `mode=projection, live=false, realtime=false, cached=true`；读取最后 projection_run 的 watermark/finished_at/object_refs；重新读取源水位比较：相等 up_to_date，不同 stale + lag_reason=source_watermark_changed，源不可用 stale_offline + source_available=false + 明确消息不是实时数据；rows 来自最后快照 object_refs 并受当前权限过滤；projection 不接受 filters/sort/aggregate（validation）。
- preview plan 持久化 config 与预览证据；live preview 不改投影/不落库复制。
- 测试覆盖：实时源更新可见、过滤 pushdown source、watermark、权限/错误属性；预算不足不执行；排序/聚合下推；投影 up_to_date/stale/stale_offline；HTTP roundtrip。

验证：

- 新增 `tests/test_binding_preview.py` 5 项；全量后端 **1587 passed, 3 skipped**。

下一步：M04.4 结构漂移（schema.diff、before/after 快照、breaking/affected refs、修复后阻塞解除）。

## 2026-12-25 · Round 19 · M04.4 结构漂移

状态：M04.4-A/B/C 完成（M04 数据接入四个功能全部完成）。

实现：

- 新增 `application/schema_drift.py`：`SchemaDrift`，挂接 `platform.schema` / `platform.schema_drift` / `platform.data.schema_diff`；HTTP `/schema/diff`、`/schema/recheck`、`/schema/blocks`、`/schema/remap-tasks`、`/schema/describe`；MCP schema 管理域。
- `schema.diff(before_ref, after_ref)`（viewer）：读取不可变 source_snapshot，输出 breaking[]/added[]/affected_refs[]/affected_details/affected_properties；支持 asset_removed、column_removed、type_narrowed、type_changed、unit_changed、nullability_narrowed、enum_narrowed；added 包含 asset_added、column_added、type_widened；相同/空 refs 校验。
- 依赖反查：通过 projection/read_plan 映射将 source asset+field 映射到 object_type/property，再匹配 metric.field/time_field/dimensions、rule.condition/when/aggregate、application/ui_draft/ui_generation/smartui_rule_pack 等组件中的字段引用；projection/read_plan 本身也作为 affected refs。未命中字段的无关 projection/read_plan/metric/rule/app 不计入。
- 有 breaking 时创建 schema_block（status=blocked，affected_refs）与 schema_remap_task（open，记录涉及字段/建议“新绑定版本，不覆盖线上”）；`schema.assert_publish_allowed` 对受影响 refs 抛 GateError，无关 refs 放行；`schema.is_blocked`/`blocks` 可查。
- `schema.recheck(diff_ref, after_ref)`（editor）：重新计算 restored snapshot，无 breaking 才把 block/remap_task 置 resolved，保留原 diff/recheck 历史；否则维持 blocked。
- 修复后不改写现有 projection/read_plan 内容（测试对比原 projection 行未变）；diff 是纯影响报告+阻断/任务记录。
- 验收：删除 amount 列标出 rule_amount、application app_amount、metric_amount、proj_orders、read_amount；保留 status 无关引用；恢复 amount 后 recheck passed 并解除 block。

验证：

- 新增 `tests/test_schema_drift.py` 4 项：删除 amount 的 dependents/block/unrelated allowed/原定义不变、恢复后 recheck resolved/历史保留、类型收窄/单位/非空/枚举/新增/类型变宽、HTTP diff/blocks/非法 ref。
- 全量后端 **1591 passed, 3 skipped**。

下一步：M05.1–M05.3 本体建模与版本发布（影响分析/发布回退），或按 B3 推进 M04 已收尾。

## 2026-12-25 · Round 20 · M05.1 对象与属性

状态：M05.1-A/B/C 完成。

实现：

- 新增 `application/ontology_edit.py`：`OntologyEdit`，挂接 `platform.ontology_edit` / `platform.ontology`；HTTP `/ontology/drafts`（GET/POST）、`/ontology/drafts/{ref}`、`/suggest`、`/suggestions/{sid}/accept|reject|edit`、`/undo`、`/save`；保留旧 `/ontology/draft` 与 `platform.ontologies.draft` 的 text/apply/provider 语义。
- `draft(base_version, type_patch)`：以 live ontology 版本为基线创建独立 `ontology_edit_draft`；base_version 不匹配冲突；type_patch 可新增/更新对象和属性；diff 输出 added/updated/removed objects/properties/relations/vocabulary；live ontology 记录不变。
- `suggest(terms, fields)`：从业务术语生成 add_alias/link_alias/add_object，从字段生成 add_property/update_property/propose_identity，附 source（field、origin、business_term），字段类型推断、单位、描述、identity 候选；同名异义（跨对象属性类型/单位/描述不同）requires_choice+conflicts+choices。
- 建议逐项 accept/reject/edit/undo：accept 再校验 identifier/type/required/enum/identity/compatibility；重复属性必须显式 update_property；不兼容变更需 confirm_breaking；非法 accept 回滚不留脏数据；reject 不改草稿；undo 恢复上一动作；history 保留。
- `save_draft` 写入独立 `ontology_saved_draft`，不写 live ontology；保存前完整 validate。 
- 兼容修正：曾误覆盖旧 `tests/test_ontology_edit.py` 与 `platform.ontologies.draft`，已从 git 恢复原测试文件并将新测试移至 `tests/test_ontology_edit_drafts.py`；`platform.ontologies.draft` 使用 dispatcher：旧 text/apply/provider 调用原 DraftOntologyFromText，base_version/type_patch 调用 M05.1。

验证：

- 新增 `tests/test_ontology_edit_drafts.py` 6 项；原 `tests/test_ontology_edit.py` 13 项回归；全量后端 **1597 passed, 3 skipped**。
- 验证：draft/diff/live 不变、术语字段来源与 lifecycle、拒绝不改、同名异义 choice、非法属性回滚、兼容性确认、save 隔离、HTTP roundtrip。

下一步：M05.2 关系与路径（relation.check、方向/基数/键类型、多路径口径选择）。

## 2026-12-25 · Round 21 · M05.2 关系与路径

状态：M05.2-A/B/C 完成。

实现：

- 新增 `application/ontology_relations.py`：`OntologyRelations`，挂接 `platform.relation` / `platform.relations`；HTTP `/relation/describe`、`/ontology/drafts/{ref}/relations/check`、`/relations/define`、`/paths/select`、GET `/paths`；MCP relation 域。
- `relation.check(draft_ref, endpoints, cardinality, **options)`：endpoints 支持 `[source,target]`/对象；cardinality 规范化；校验端点存在、非法基数、重复关系名、基数冲突、重复逆名、连接键字段存在、源/目标键类型一致；未找到路径 no_path；多路径 multiple_paths 且 requires_choice=true、auto_selected=null。
- 路径 DFS（简单路径、最大 5 跳）：path_id/path_version/edges（relation/from/to/direction/inverse/cardinality/description）/hops/semantics；保留 direct 与多跳口径差异；`samples` 返回两端对象样例（统一对象查询，不可用时空）。
- `relation.define(...)`：写 draft.relations（source/target/description/cardinality/inverse/source_key/target_key/direction）；重复名称默认拒绝，需 `mode=update`；`keys` 校验，方向仅 forward/inverse/both；不改 live ontology。
- `select_path(draft_ref, source, target, path_id)`：把 path_id/path_version/edges/hops/semantics 固定到 draft.path_selections，记录 selected_at/by；`check(path_version=...)` 只返回固定版本；`selected_path` 查询；不自动选择。
- 验收：TollStation→Operator 同时存在 operated_by 直达与 belongs_to→Region→manages 两跳；两边均由路径解释与描述展示；选定两跳后固定 path_version 可查询；重复/冲突/要点校验覆盖。

验证：

- 新增 `tests/test_ontology_relations.py` 4 项；全量后端 **1601 passed, 3 skipped**。

下一步：M05.3 映射与交接（mapping.validate、字段源引用/转换/空值策略/主键/目标属性、快照映射与外部 AI 接手）。

## 2026-12-25 · Round 22 · M05.3 映射与交接

状态：M05.3-A/B/C 完成。

实现：

- 新增 `application/ontology_mapping.py`：`OntologyMapping`，挂接 `platform.mapping` / `platform.mappings`；HTTP `/mapping/describe`、`/mapping/drafts/{ref}`、`/mapping/configure`、`/mapping/confirm-keys`、`/mapping/validate`、`/mapping/handoff`、`/mapping/load-authorized`、`/mapping/submit`；MCP mapping 域。
- `mapping.configure` 保存每个字段的 source_field、target_property、transform、null_policy/default、is_key；配置版本递增，key_fields 改变需重新确认。`mapping.get` 可读。
- `mapping.validate(draft_ref, snapshot_ref, key_fields[])` 生成 `mapping_validation_report`，返回 report_ref/blockers/fields samples；绑定 draft_digest、snapshot_digest、mapping_version、key_fields；逐字段 samples 显示 before/after/status。
- 校验：source_field missing、target property missing、invalid transform/null policy、transform_error、null_value、type_mismatch、required_property_unmapped、unknown_key_field、duplicate_key、composite_key_unconfirmed、snapshot_asset_missing/target_type_missing。
- `mapping.confirm_keys` 人工确认复合键，confirmed_key_fields 记录确认人/时间，同时激活 key_fields；确认后外部校验可继续；未确认复合键 blocker；坏 transform/null/required 等被阻断。
- `mapping.handoff` 通过现有 task handoff（task.read/input.write，task_id/grant_ref，expiry）授权外部接手；`load_authorized` 用 actor + task_id + grant_ref 取授权草稿/映射/脱敏 snapshot 列，不返回 datasource config、credential_ref 或 raw rows；`submit` 要求当前 grant，用 draft_digest 与 report 校验，旧 draft digest/旧 report 抛 ConcurrencyConflictError 且要求重新比较。
- 验收：人工确认 vehicle_id+site_id 复合键后校验通过；改草稿后旧 digest 提交被拒；旧报告提交被拒；外部读者看不到源凭据；新报告可继续提交。

验证：

- 新增 `tests/test_ontology_mapping.py` 5 项；全量后端 **1606 passed, 3 skipped**。

下一步：M05.4 影响与发布（发布候选/审批/回退，或按计划推进后续模块）。

## 2026-12-25 · Round 23 · M05.4 影响与发布

状态：M05.4-A/B/C 完成；M05 全部 4 项功能完成。

实现：

- 新增 `application/ontology_release.py`：`OntologyRelease`，挂接 `platform.release` / `platform.ontology_release`，并挂 `platform.ontologies.preview_release/apply_release`；HTTP `/release/describe`、`/release/candidates/{ref}`、`/release/releases/{ref}`、`/release/preview`、`/release/request-approval`、`/release/approve`、`/release/apply`、`/release/rollback`；MCP release 域。
- `release.preview(draft_ref)`：冻结 `ontology_release_candidate`（candidate_ref/digest、base_ontology_id/base_version/base_digest、draft_digest、ontology_payload、diff、breaking、migration_plan、rollback_plan、runtime_impact、validation_errors、affected），对比当前激活 ontology 与 draft。
- 影响分析：`_structural_diff`、`check_compatible`、`validate_ontology`、`_state_violations`；扫描 rule、application、ui_draft、ui_generation、smartui_rule_pack/workflow_* 中的对象/属性引用并输出 affected rules/pages/workflows/other/refs；生成迁移步骤和回退说明（定义恢复 vs 已写业务数据不重写）。
- 审批：`request_approval` 创建 `ontology_release_approval`（requester、pending、expiry、candidate binding）；`approve` 要求另一位 editor，非 requester，不能自批，状态 approved/rejected。
- `release.apply(candidate_ref, approval_ref)`：校验 candidate digest、approval 绑定/状态/过期、当前激活 ontology 的 version/digest == 预览基线、draft digest 未变；schema validation 失败拒绝；SchemaPublisher 发布新定义并回放无参 read_plan 关键查询；成功提交旧版 deprecated/新版 published、消耗批准、写 `ontology_release` 记录；失败（含 simulate_failure）恢复上一可用定义并写独立 `ontology_release_event`。
- `release.rollback(release_ref)`：只允许当前为该 release 的新版时回退；恢复上一可用定义和运行时 schema，`definition_restored=true`、`business_data_rewritten=false`，另记 rollback 事件，不覆盖原 release。
- 验收：审批后改字段 → 旧候选 apply 抛 ConcurrencyConflictError，新候选用旧 approval 被拒，需重新 preview+approve；当前版移走后旧基线候选被拒；模拟发布失败 → 上一可用定义恢复；手动 rollback → 查询旧定义恢复且事件分开。
- 附带修正：`ontology_edit._live` 改用 `active_ontology_row`，保证连续 release 切换后 M05.1 草稿基线读取最新激活定义。

验证：

- 新增 `tests/test_ontology_release.py` 5 项；全量后端 **1611 passed, 3 skipped**。

下一步：B3 查询/对象探索与指标（M06.1–M06.4）或按 README 顺序推进剩余模块。

## 2026-12-25 · Round 24 · M06.1 对象集与查询

状态：M06.1-A/B/C 完成。

实现：

- 新增 `application/object_sets.py`：`ObjectSetService`，挂接 `platform.objects` / `platform.object_sets`；HTTP `/objects/query/describe`、POST `/objects/query`（typed predicate/cursor 模式，保留旧 unified/offset 模式）、GET/POST `/objects/sets`、GET `/objects/sets/{ref}`、GET `/objects/query/evidence/{ref}`；MCP objects 域。
- `objects.query(type_ref, predicate, sort, cursor, limit, paths)`：类型化谓词树 AND/OR/NOT、eq/ne/gt/gte/lt/lte/in/contains/exists/is_null/starts_with/between 和旧 flat operator；字段必须在本体属性且类型匹配（datetime 区间可用 gte/lte）；`type_ref` 支持 `object:Vehicle`；委托 `UnifiedObjectQuery` 读取 runtime+virtual，按 identity 去重并返回 paths/冲突。
- 稳定分页：sort 支持 `field`/`-field`/items，总追加 business_key/type/id；cursor 为 base64 JSON，绑定 query_digest（ontology id/version、predicate、sort、paths、actor/masked scope）与 snapshot_digest；不匹配 query 抛 ValidationError，快照变化抛 ConcurrencyConflictError；next_cursor 末页 null；evidence_ref 保存 query/snapshot/auth_scope/row_ids。
- 安全：通过 PEP 计算 object.read field_mask 字段，masked field 用于 predicate 或 sort 抛 AccessDeniedError（不能用于筛选/排序推断）；返回对象仍由 UnifiedObjectQuery/PEP 掩码。
- 对象集：`save_set` mode=dynamic 保存条件/版本（读取 get_set 时重算），mode=snapshot 冻结 rows/total/snapshot_digest；list_sets/get_set 可查询；动态 vs 快照验证新增对象后 total 分别 3 vs 2。
- 验收：runtime+virtual 同一流水 C001 合并一条 paths=2，翻页 C001→C002 无重复；改查询/改快照使用旧 cursor 被拒；masked plate filter/sort 被拒；snapshot 冻结后新增对象不影响冻结集；HTTP typed query/set roundtrip。

验证：

- 新增 `tests/test_object_sets.py` 4 项；全量后端 **1615 passed, 3 skipped**。

下一步：M06.2 状态与数字孪生（replay/as_of、乱序旧事件、有效时间/采集时间、模拟隔离）。

## 2026-12-25 · Round 25 · M06.2 状态与数字孪生

状态：M06.2-A/B/C 完成。

实现：

- 新增 `application/twin_replay.py`：`TwinReplayService`，挂接 `platform.twin_replay`、`platform.twin`，并把 replay/record_event/diff/events/get_simulation 挂到现有 `platform.digital_twin`；HTTP `/twin/replay/describe`、`POST /twin/replay`、`POST/GET /twin/events`、`POST /twin/diff`、`GET /twin/simulations/{ref}`；MCP twin/twin_replay 域。
- `record_event`（editor，append-only `twin_event`）：object_ref、effective_at、captured_at、source、event_seq、properties；字段必须属于 published object type；对象必须存在；未给 event_seq 时按对象事件数自动递增。
- `replay(object_ref, as_of, scenario?)`（viewer）：合并 runtime change log（`history.visible_changes` 过滤+脱敏）与 twin 观测事件；按 effective_at 再 event_seq 排序；返回 `state`（exists/properties/state_hash）、`current_state`、`events`/`event_refs`（source、effective_at、captured_at、changes/properties）、`state_diff`、`uncertain/uncertainty/conflicts`。
- as_of：用 `history.object_at_time` 构造历史基线，只应用 cutoff 之前事件；返回与当前状态字段差异；`twin.diff(from_time,to_time)` 比较两个时刻状态；越界历史窗口由现有 history 拒绝。
- 乱序：旧 effective_at 事件即使晚到也按有效时间排在前面，应用后不会覆盖较新事件值；实测 balance=70 不变成 40。
- 同时间冲突：同 effective_at 且同 event_seq 的 twin 事件字段值不一致 → `uncertain=true`，conflicts 列出 field/values/event_refs；同时间不同 seq 按序号视为已解决。
- scenario：调用现有 copy-only `digital_twin.simulate`，输出 `simulated_state`，持久化独立 `twin_simulation`（isolated/no_side_effects=true），不写线上对象、不写 ExecutionLedger；实测模拟停站 status=closed 后线上 station 与 execution ledger 均未变。
- 验证：新增 `tests/test_twin_replay.py` 4 项；全量 **1619 passed, 3 skipped**。

下一步：M06.3 指标与目标（metric.compute、版本/窗口/维度/目标、金额精确聚合、缺数不补零）。

## 2026-12-25 · Round 26 · M06.3 指标与目标

状态：M06.3-A/B/C 完成。

实现：

- 新增 `application/metric_analytics.py`：`MetricAnalytics`，挂接 `platform.metric`/`platform.metric_analytics`，并把 compute/configure_compute/create_goal/get_goal 挂到现有 `platform.business_metrics`；HTTP `/metric/describe`、`/metric/config`、`/metric/configure`、`/metric/goals` GET/POST、`/metric/goals/{ref}`、`/metric/compute`、`/metric/drilldown`；MCP metric/metric_analytics 域。
- `metric_version` 解析支持 `key@vN`、`metric:id`、dict、latest key；`window` 支持 {start,end}、[start,end]、时间戳、seconds/at；配置 `configure` 保存 dimensions、granularity、dedupe_key、unit/source_unit/conversion_factor、timezone、denominator_field、missing_policy、expected_dimensions/expected_groups、goal_ref，并校验字段/类型/时区/数值等。
- 聚合：Decimal 精确加总/平均/极值/计数，HALF_UP 按 metric precision 舍入；分→元默认 0.01 仅乘一次；不浮点近似金额；dedupe_key 去重并计 duplicates_removed；窗口/时间字段缺失去重/排除统计。
- `metric.compute(metric_version, window, dimensions[], goal_ref?)` 返回 values[]（dimensions、value、value_exact、rows、included/null/invalid、denominator、status、computable）、overall、unit、completeness（expected/observed/missing/unexpected groups、scope_ratio、rows_total/considered/excluded_window/missing_time/invalid_time/duplicates_removed、null/invalid、missing_policy）、goal（actual/target/gap/status/announced/met）、formula、watermark、window、result_ref。
- 缺数：expected_dimensions/expected_groups 缺失的组输出 value=null/status=missing，不补零；completeness.complete=false。分母字段求和为 0 的组 value=null/status=not_computable/computable=false。missing_policy=fail 且范围不完整时抛 ValidationError。
- 目标：`create_goal` 绑定 metric key/version、target、period、direction、tolerance；compute 传 goal_ref 或配置默认 goal_ref，返回 actual/target/gap/formula；范围不完整时 status=incomplete、met=false、announced=false，即使 actual 超过 target；完整且达标才 announced=true。
- drilldown：result_ref 存分组授权对象 ref，读取时通过 gateway 重读 + security.filter_objects 再授权，返回 group/rows/total/authorized。
- 验收：12345 分→123.45 元（仅一次），D1 重复去重 1，窗口外 OUT 排除，S1=123.45/S2=50.05/S3 missing=null，overall=173.50；目标 100 时 actual=173.5 但因缺 S3 status=incomplete/announced=false；denominator attempts 为 0 的 S2 组 not_computable。

验证：

- 新增 `tests/test_metric_compute.py` 3 项；全量后端 **1622 passed, 3 skipped**。

## 2026-12-25 · Round 27 · M06.4 追问与证据

状态：M06.4-A/B/C 完成；M06 全部 4 项功能完成。

实现：

- 新增 `application/query_refine.py`：`QueryRefineService`，挂接 `platform.query` / `platform.queries` / `platform.query_refine`；HTTP `/query-refine/describe`、POST `/query-refine/create|refine|recompute|feedback`、GET `/query-refine/{ref}`、`/query-refine/evidence/{ref}`、`/query-refine/feedback/{ref}`；MCP query_refine 域。
- `query.create` 支持 object 与 metric 两类查询树并立即执行；保存不可变 version/root_ref/parent_ref/evidence_ref/result。
- `query.refine(query_ref, patch)`：仅覆盖 patch 显式键（未知/空 patch 校验失败）；原查询记录和旧 version 不变，新 query_ref 递增 version 并保留父子链；diff 列出 path/before/after。
- 阶段区分：metric query 的 `detail_filter` 在聚合前经 typed object predicate 预过滤；`post_filter`/`aggregate_filter` 在 metric 聚合值上过滤（gt/gte/lt/lte/eq/ne/in/between，数值用 exact Decimal）；sort 支持 `-value`，按聚合结果降序；limit。
- 歧义：metric query patch 用 `filter` 时返回 `ambiguous=true` 与 detail_filter / post_filter candidates，不创建新查询、不改原记录；要求用户选择。
- evidence：保存 versions（ontology/metric）、window、rules（detail_filter/post_filter/sort/dimensions 及 metric 配置 unit/source_unit/conversion_factor/dedupe_key/granularity/timezone/missing_policy）、input_digest（只由查询树+版本决定）、result_ref/result_digest、diff、parent_evidence_ref、computed_at。
- `query.recompute` 重复执行同一 query_ref：新 evidence、相同 input_digest、原 query 不变；`query.feedback` 记录 correct/incorrect/partial + correction，`list_feedback` 可审计（不自动改写查询树）。
- 附带扩展：`MetricAnalytics.compute` 增加可选 `predicate`，聚合前过滤 runtime objects（供 query detail_filter）。
- 验收：近七天华东 region 不变，按 unit 汇总 一队 16000 / 二队 10000 / 三队 12000；post_filter value>10000 后只剩一队、三队（边界 10000 严格排除）；再 `-value` 排序 16000 > 12000；区域 detail_filter 与 window 保持不变。HTTP create/refine/get/evidence/feedback 通过。

验证：

- 新增 `tests/test_query_refine.py` 4 项；全量后端 **1626 passed, 3 skipped**。
- object-query 的基础 refine 也做了手动冒烟（predicate 变更 diff 正确）。

下一步：B4 规则、事件与业务处置（M07.1–M07.4）。

## 2026-12-25 · Round 28 · M07.1 规则包

状态：M07.1-A/B/C 完成。

实现：

- 新增 `application/rule_trace.py`：`RuleTraceService`，挂接 `platform.rule`/`platform.rule_evaluation`，并挂 `platform.rules.evaluate_version`/`replay_version`/`get_evaluation_evidence`；HTTP `/rule/describe`、POST `/rule/evaluate|replay`、GET `/rule/evidence/{ref}`；MCP rule/rule_evaluation 域。
- `rule.evaluate(rule_version, object_refs[], window)`：rule_version 支持 id/id@vN/{id,version}，版本不符 NotFound；约束规则用三值 trace（true/false/unknown），缺字段或 null 且非 is_null/not_null => unknown；前提 when 亦进行三值判断；返回 hits/unknowns/evidence_ref，并保存 `rule_evaluation_evidence`（rule snapshot、ontology version、window、refs、hits、unknowns、input_digest、trial=true、side_effects=false）。
- hits 含 rule_id/rule_name/rule_version/object_ref/type/id/severity/priority/field/actual/operator/expected/condition/when/trace/judgment/explanation；unknowns 含 reason/missing_fields/trace，不视为正常；passed/complete 分别反映错误命中与 unknown。
- 阈值验收：gt100 时 V001=100 等值不命中，V002=20 下方不命中，V003=150 上方命中，V004 缺 balance 进 unknowns。
- `rule.replay`：正反样本 expected_hit，false_positives/false_negatives/mismatches，baseline_rule 快照比较 added_hits/disappeared_hits（lt100→gt100：新增 V003，消失 V002），unknown 样本 all_samples_pass=false；用 rule graph 的 conflicts_with 同时命中检测 conflicts，冲突时 auto_disposition_allowed=false。
- 试运行只存 evidence/audit，不写事件、不改规则或对象。

验证：

- 新增 `tests/test_rule_trace.py` 3 项；全量后端 **1629 passed, 3 skipped**。

下一步：M07.2 事件契约与传输（event.accept、去重、未知版本隔离、订阅授权投递、撤权停发、人工重放保留事件 ID）。

## 2026-12-25 · Round 29 · M07.2 事件契约与传输

状态：M07.2-A/B/C 完成。

实现：

- 新增 `application/event_transport.py`：`EventTransportService`，挂接 `platform.event`/`platform.event_transport`；HTTP `/event/describe`、POST `/event/sources|accept|dispatch|replay|subscriptions`、`/event/subscriptions/{ref}/revoke`、GET `/event/receipts/{ref}|deliveries|quarantine|subscriptions`；MCP event/event_transport 域。
- `accept(source_ref, event_id, schema_version, body)`：解析 event type+schema version、EventContract 载荷必填/类型/未知字段校验、登记 source_ref/event_id/event_type/version/object_key/occurred_at(UTC)/dedupe_key/event_digest；receipt_ref 由 workspace+source_ref+event_id 决定。
- 幂等：同三元组同 digest 返回同一 receipt、duplicate=true、不新增 inbound_event/delivery；同三元组异载荷进入 `event_quarantine` reason=dedupe_conflict 且不产生业务效果；未知 schema_version 进入 unknown_schema_version 隔离，不投递。
- 订阅：`subscribe`（security.manage）kind webhook/bridge、event_types、url、secret、field_map、include_envelope、max_attempts、backoff_seconds；accept 只为 active 匹配订阅创建 `event_transport_delivery`；`revoke_subscription` 撤权；撤权/授权失效的 pending delivery dispatch 时标 revoked 不发送，新事件无 active 匹配不投递。
- 投递：dispatch 经 platform.webhooks._deliver 签名 POST（X-Onto-Event / X-Onto-Event-Id / X-Onto-Signature），每条 subscription 独立 delivery/attempts/status；有界重试，超过 max_attempts 进 dead；失败隔离不影响其他订阅成功投递；默认 backoff 0 可配置。
- 人工 replay：指定 receipt/subscription 重置 pending、attempts=0、manual_replay_count+1，保留原 event_id（header 和 envelope id）；重新 dispatch 成功。
- 验收：重复投递 transport 调用仍 1 次；异载荷载荷冲突 quarantine；未知版本 quarantine 无投递；双订阅一成功一失败，失败重试到 dead 后人工 replay 成功且 event_id 原值；撤权 pending 不发送；HTTP accept/duplicate 验证。
- 验证：新增 `tests/test_event_transport.py` 5 项；全量 **1634 passed, 3 skipped**。

下一步：M07.3 业务动作（action.execute、preview、审批、幂等、下游响应丢失对账、禁止无查证自动重试）。

## 2026-12-25 · Round 30 · M07.3 业务动作

状态：M07.3-A/B/C 完成。

实现：

- 新增 `application/business_actions.py`：`BusinessActionService`，挂接 `platform.action`/`platform.business_actions`；HTTP `/action/describe`、GET `/action`、POST `/action/register|preview|request-approval|approve|execute|reconcile|recommend`、GET `/action/receipts/{ref}|previews/{ref}`；MCP action/business_action 域。
- `register`：target_type、handler_key 或 capability/function、requires_approval、queryable、idempotent、affected_fields、rule_ids、params_schema、compensation；`recommend` 从 `rule_evaluation_evidence` hits 匹配动作对象类型/rule_ids 输出处置建议。
- `preview`：目标 before、参数校验、affected fields/impact、补偿范围 supported/max_amount、requires_approval、稳定 idempotency_key、preview_digest；不可见/不存在目标拒绝。
- `request_approval`/`approve`：另一位 editor 审批，绑定 preview_ref/digest/action/target，过期校验；批准消耗。
- `execute`：先验证审批与预览目标摘要（预览后对象变化 ConcurrencyConflictError）；先写 `action_intent` 和 `action_execution` running 再调用下游；写后经 gateway 读取实际对象，verification 含 before/after/changed_fields/readback_ok。重复成功提交返回同 receipt 不重复调用下游；idempotency key 绑定 action/target/params。
- 下游未知：response lost/异常 -> unknown/manual_required；queryable 时调用 handler.query 对账，applied=true -> succeeded 不再调用 apply；applied=false -> failed（不自动重试）；无 query/无法查证 -> manual_required + needs_reconciliation，重复提交仍不自动重试。实现验收：扣款成功响应丢失，重复提交不重复扣款；无法查证保持 manual_required；预览后目标变化冲突且不调用下游。
- capability-backed action 默认调用 `platform.capabilities.invoke` 并传 idempotency_key。
- 验证：新增 `tests/test_business_actions.py` 5 项；全量 **1639 passed, 3 skipped**。

下一步：M07.4 告警闭环（alert.transition、聚合/认领/转派/超时升级/复验/重开）。

## 2026-12-25 · Round 31 · M07.4 告警闭环

状态：M07.4-A/B/C 完成；M07 全部 4 项功能完成。

实现：

- 新增 `application/alert_closure.py`：`AlertClosureService`，挂接 `platform.alert`/`platform.alerts`/`platform.alert_closure`；HTTP `/alert/describe`、GET `/alert`（state/owner/object_ref/source_type 筛选）、GET `/alert/{ref}`、POST `/alert/report`、`/alert/transition`、`/alert/escalate-overdue`；MCP alert/alerts/alert_closure 域。
- `report` 统一 source_type/source_ref/object_ref/rule_ref/severity/owner/evidence/title/message/occurred_at/window_seconds/sla_seconds/escalation_owner；按 workspace+object+rule/source+UTC 时间窗 bucket 生成 aggregation_key；同窗重复命中累计 hit_count/occurrence_count、evidence_refs、更高 severity、version++、history hit；不同对象/规则/窗口生成新 alert；support ai/system 无 object 告警。
- 状态机：open→acknowledged→in_progress→pending_verification→closed；claim=actor owner、assign/transfer 改 owner+assignment_history、start/submit、verify passed=false 回 in_progress 且 verification_failures++、(closed_at 不写)，verify true 才 closed；expected_version CAS 不匹配 ConcurrencyConflictError，非法状态/事件 ValidationError；reopen 手动重开。
- 复发：closed 同聚合键再次 report 创建新 open alert，previous_alert_ref/recurrence_of/root_alert_ref/recurrence=true；原 closed 记录保留并写 recurred_alert_ref；后续命中累计到新 alert。
- 超时升级：escalate_overdue 按 sla_due_at/next_escalation_at 升级 severity/escalation_level、可选 escalation_owner、更新 next_escalation_at，history 记录。
- 验证：新增 `tests/test_alert_closure.py` 5 项（同窗累计/对象规则窗口拆分、状态机/转派/复验失败/关闭、复发链接、超时升级、HTTP report/transition/list/get）；全量 **1644 passed, 3 skipped**。

下一步：进入 M08 智能视图与应用交付（AI 生成页面、编译预览、局部修改、应用发布）。

## 2026-12-25 · Round 32 · M08.1 意图与页面草稿

状态：M08.1-A/B/C 完成。

实现：

- 新增 `application/page_planner.py`：`PagePlannerService`，挂接 `platform.page`/`platform.page_plan`/`platform.pages`；HTTP `/page/describe`、POST `/page/plan`、GET `/page/drafts`、`/page/drafts/{ref}`；MCP page/page_plan 域。
- `page.plan(intent, context_ref, query_refs[])` 接受字符串/对象 intent（audience/question/object_type/dimensions/metrics/time/visualization），可选上下文时间窗；读取每个 saved_query 的 kind/metric_version/dimensions/sort/window/filter stages/unit/evidence_ref/result_ref。
- 组件绑定 query_ref、value_field/value、dimension_field(s)、unit、evidence_entry（query_ref/evidence_ref/result_ref，per_value_reference=true），数据只从 query_ref 获取；不复制 intent 中模型 values/业务字面值（测试假值 999999 忽略）。
- 按 query/intent 选择 trend/ranking/table/bar/summary：趋势带 time_bucket x_field，排行带 value desc，明细 table，object query 默认 table；空态 text=无匹配、zero_fill=false，错误态 show_reason=true 不显示零。
- 未解析：缺统计口径 -> missing_statistical_definition + 询问问题/metrict candidates；无效/缺失 query_ref -> missing_query_binding；无效 context -> missing_context；有 unresolved 时 status=needs_clarification、compilable=false，组件为绑定就绪部分；`page_plan_draft` 保存并含 digest。
- 验证：新增 `tests/test_page_planner.py` 4 项；修复 M06.2 twin_replay 测试中墙钟敏感的旧断言（事件 effective_at 未来+1s 与当前 replay 的非确定性），全量 **1648 passed, 3 skipped**。

下一步：M08.2 编译与预览（view.compile、引擎版本/诊断、白名单/绑定/布局、失败保留上次产物）。

## 2026-12-25 · Round 33 · M08.2 编译与预览

状态：M08.2-A/B/C 完成。

实现：

- 新增 `application/page_compiler.py`：`PageCompilerService`，挂接 `platform.view`/`platform.page_view`/`platform.view_compiler`；HTTP `/view/describe`、GET/POST `/view/engines`、POST `/view/engines/uninstall|restore`、POST `/view/compile|retry|preview|edit-draft`、GET `/view/artifacts/{ref}`；MCP view/page_view/view_compiler 域。
- 引擎：view_engine record（version/source/dependencies/available_dependencies/component_whitelist/config_locations/tool_panel/installed/engine_digest）；默认 bundled 0.1.0；uninstall 后 compile 返回 engine_uninstalled + config_locations + tool_panel_available=true；restore 后可 retry；缺失/来源空/依赖缺失对应诊断。
- 草稿诊断：unresolved binding 阻止编译；组件白名单、component_id 唯一、query/evidence bindings、value_field、unit、empty/error 状态、trend x_field、12 列网格边界与重叠、query_refs 可读性。
- 成功产物 `view_artifact` 绑定 draft_digest + engine_version/engine_digest + components/query_refs + preview.interactive；失败保存 attempt，返回 previous artifact（new_artifact_ref=null），旧 artifact 不清理；retry 重试；edit_draft 创建新草稿手动修复后编译。
- 验证：`tests/test_page_compiler.py` 5 项（成功产物/digest/preview、移除恢复引擎、依赖/来源诊断、未解析/非法组件/布局与手动修复、HTTP）；全量 **1653 passed, 3 skipped**。

下一步：M08.3 局部修改与撤销（page.patch、稳定组件 ID、受影响查询/共享筛选器、逆 patch 与冲突）。

## 2026-12-25 · Round 34 · M08.3 局部修改与撤销

状态：M08.3-A/B/C 完成。

实现：

- 新增 `application/page_patching.py`：`PagePatchService`，挂接 `platform.page_patch`，并把 `patch/undo/compare/get_patch` 挂到 `platform.page`；HTTP `/page/patch/describe`、POST `/page/patch|undo|compare`、GET `/page/patches/{ref}`；MCP page_patch 域。
- `page.patch(draft_ref, component_id, changes)` 递归合并 changes（支持 `__delete__`），稳定组件 ID 禁止改名，返回 new_ref、affected_ids、inverse_patch、patch_ref；新草稿写 parent_draft_ref/before_ref/after_ref、draft_version++、重算 digest，原草稿不变。
- affected_ids：改动组件 + `query:<ref>` + 命中的共享 `filter:<id>`；纯 options/threshold 只影响该组件；binding/query/filter 改动时纳入共享同 query 的组件；`affected_shared_filters` 返回过滤器详情。
- inverse_patch 绑定 `from_ref` 与 `expected_draft_digest`；`page.undo` 仅在匹配后继时应用逆操作并调用 view.compile 重新校验，冲突抛 ConcurrencyConflictError；`page.compare` 返回两侧组件快照与路径 diff。
- 验收：仅改排行 threshold 20000 时趋势组件绑定/布局和排行布局不变、affected 不含趋势，undo 后组件与 digest 回到原快照且 compile 成功；共享 query/筛选器影响范围、冲突逆操作拒绝和双版本 compare、HTTP patch/get/compare/undo 均验证。
- 验证：`tests/test_page_patching.py` 4 passed；全量 **1657 passed, 3 skipped**。

下一步：M08.4 应用发布与导出（app.publish、审批、previous_ref、下载授权复核）。

## 2026-12-25 · Round 35 · M08.4 应用发布与导出

状态：M08.4-A/B/C 完成；M08 全部 4 项功能完成。

实现：

- 新增 `application/app_delivery.py`：`AppDeliveryService`，挂接 `platform.app`/`platform.app_delivery`/`platform.app_publish`/`platform.app_export`；HTTP `/app/describe`、GET `/app/published|published/{ref}|resolve|exports/{ref}`、POST `/app/bundle|role-preview|request-publish-approval|approve-publish|publish|rollback|export|exports/download|exports/revoke`；MCP app/app_delivery/app_publish/app_export 域。
- `app.bundle`：artifact_refs → artifact_digest/draft_digest/engine_digest/query_refs，加载 saved_query 生成 query_dependencies/query_digest/columns，打包 navigation/roles/description 为 candidate，bundle_digest 稳定绑定。
- `app.role_preview`：按 role hidden_columns/allowed_columns 过滤列和预览行，输出可见/隐藏列、artifacts/navigation。
- 发布：独立 `app_publish_approval`，绑定 bundle_ref+bundle_digest，另一 editor 批准，owner 通过新增 `application.publish` 发布；创建 frozen `app_published_version`，按 app name 维护 pointer（published_ref/previous_ref/history），旧版本保留 superseded 可访问；无 approval/失败不改指针；`app.rollback` 切换回 previous/target。
- 导出：新增 `application.export` editor 权限；`app.export(role,ttl_seconds)` 生成带 share_token/share_link/expires_at 的 `app_export`，按 role 过滤 rows/columns；`app.download` 重新检查当前 membership(ticket valid token/expiry/revoked)，按当前 workspace role 再次应用列掩码且不扩大生成时范围；移除成员/降级/过期/撤销均拒绝或进一步遮罩。
- 验收：viewer preview/export/download 无 secret_margin/owner_phone；导出后移除成员无法下载；过期和手工 revoke 拒绝；editor 降级 viewer 后下载被重新遮罩；v1 发布后 v2 发布仍可 get v1，失败发布不改 v1 指针，rollback 恢复 v1；HTTP bundle/preview/approval/publish/resolve/export/download/published 验证。
- 验证：`tests/test_app_delivery.py` 4 passed；全量 **1661 passed, 3 skipped**。

下一步：进入 M09 身份治理与运行保障。

## 2026-12-25 · Round 36 · M09.3 插件与外发

状态：M09.3-A/B/C 完成。

实现：

- 新增 `application/plugin_runtime.py`：`PluginRuntimeService`，挂接 `platform.plugin`/`platform.plugin_governance`/`platform.plugins`；HTTP `/plugin/describe`、GET `/plugin/plugins|quota/{v}|runs|outputs/{ref}`、POST `/plugin/register|run`；MCP plugin/plugin_governance/plugins 域。
- `plugin.register` 声明 plugin_version/handler_key、allowed_tools/data_categories/columns/network_targets、limits/quota_limit/exit_policy/output_schema/isolation。
- `plugin.run`：quota reserve，预检 columns/tools/network_targets/data_categories 白名单，未授权 raise AccessDeniedError 并写 denied run；rows 仅保留 allowed_columns，超 max_rows 截断并记录 cropped/rows_truncated；PluginContext.request_tool/request_network/request_columns/consume/check_deadline；ThreadPoolExecutor 超时返回 timeout，预算耗尽返回 budget_exceeded，finally 释放 quota；成功输出做 output_schema 类型/JSON/max_output_bytes/outbound targets/data_categories 检查，失败 output_rejected；isolation.enforced=false 拒绝运行。
- 安全验证：handler payload 无未授权列；输入含 sk-super-secret/隐藏列值/手机号时 audit 只含 digest/counts/refs；未授权列/工具/网络/数据类别和 handler 运行时越权拦截；timeout 后 quota in_use=0 available=1 且第二次运行成功；budget_exhausted/output_type_error/outbound_denied/no-isolation 均验证。HTTP register/run/output/quota/runs 验证。
- 验证：`tests/test_plugin_runtime.py` 5 passed；全量 **1666 passed, 3 skipped**。

下一步：M09.4 审计与运维（trace.inspect、按任务串联操作者/模型/调用/批准/变更/重试/复验、监控延迟/队列/模型异常/引擎健康并路由告警）。

## 2026-12-25 · Round 37 · M09.4 审计与运维

状态：M09.4-A/B/C 完成；M09 全部 4 项功能完成。

实现：

- 新增 `application/trace_ops.py`：`TraceOpsService`，挂接 `platform.trace`/`platform.trace_ops`/`platform.ops`/`platform.operations`；HTTP GET `/trace/describe`、`/trace/inspect`、`/ops/health`、POST `/trace/inspect|ops/health|ops/monitor|ops/probe`；MCP trace/trace_ops/ops/operations 域。
- `trace.inspect`：task_run history/step spans（operator/model/approval/change/call/retry/recheck）、关联 audit spans、ops_probe spans；limit/cursor 分页、next_cursor、query 脱敏检索；不复制 payload/result，错误文本经 sk-/Bearer/token=/password=/api_key=/userinfo/长数字脱敏，安全详情 allowlist；按 viewer 权限裁剪当前查看者。
- `ops.health/monitor`：query latency p95 阈值、queue backlog、model anomaly、engine health 四组件；monitor 逐个 report_probe 路由到 alert.report。
- `ops.report_probe`：failure 创建 system alert 并写 linked_task_id/linked_execution_id/component/probe_ref；failed probe 将 pending_verification 回退 in_progress；passing probe 才按 alert 状态机 claim→start→submit→verify passed→closed，写 recovered_by_probe_ref；trace.inspect 可查 alert_refs/probe/recheck。
- 验收：真实 task_workflow fail 注入连接失败→alert 关联 task/execution→trace 有 alert_refs/probe span→health 不关闭→成功探针关闭→trace 有 recheck；ops monitor model_anomaly 创建与恢复关闭；HTTP trace/probe/health 验证。
- 验证：`tests/test_trace_ops.py` 4 passed；全量 **1670 passed, 3 skipped**。

下一步：M10 评测、回归与发布门禁。

## 2026-12-25 · Round 38 · M10.2 模型与新人评测

状态：M10.2-A/B/C 完成。

实现：

- 新增 `application/model_evaluation.py`：`ModelEvaluationService`，挂接 `platform.eval`/`platform.model_eval`/`platform.evaluation`；HTTP GET `/eval/describe|profiles|runs/{ref}`、POST `/eval/run|verify`；MCP eval/model_eval/evaluation 域。
- 冻结四 profile：offline/small/medium/strong（model_family/model_calls_allowed/success_probability/max_tokens/max_cost/max_tool_calls/max_seconds/max_retries/rescue_probability + profile_digest）；budget 可设重复次数/重试数/预算并 clamp 到 profile 上限。
- 模板 query/rule_hit/action × 入口 assistant/workflow 重复运行；attempt 记录 first_try_success、retry_count、extra_rescue、elapsed_ms、tool_calls、tokens、cost、model_called/model_calls、planned_approval、human_assisted、failure_step/blocker、raw_result/raw_digest；usage 汇总首次成功/重试/救援/审批/人工/耗时/工具/Token/by_template/by_mode。
- 验收：offline model_calls=0；human assistance 不计自主成功；action 模板 planned_approval 单列；seed/模板/入口重跑产生 retry/rescue，raw_digest 可由 verify_run 重新模拟一致；matrix 四 profile 覆盖；HTTP run/get/verify 验证。
- 验证：`tests/test_model_evaluation.py` 4 passed；全量 **1674 passed, 3 skipped**。

下一步：M10.3 异常与恢复（fault.replay 断网/重启/撤权/版本变化/重复提交注入，账本/收据/复验检查）。

## 2026-12-25 · Round 39 · M10.3 异常与恢复

状态：M10.3-A/B/C 完成。

实现：

- 新增 `application/fault_replay.py`：`FaultReplayService`，挂接 `platform.fault`/`platform.faults`/`platform.fault_replay`；HTTP GET `/fault/describe|cases/{ref}|replays/{ref}|snapshots/{ref}|recovery-stats`、POST `/fault/cases|replay`；MCP fault/faults/fault_replay 域。
- `prepare_case` 冻结初始余额/金额/target_id；replay 每次创建临时隔离 workspace（FaultAccount 对象、初始状态），运行模拟 downstream，采集 before/after snapshots、ExecutionLedger 记录、模拟外部 receipts，清理/销毁临时 workspace，并在原 workspace 留存 fault_snapshot/fault_ledger 引用。
- 支持 boundary precheck/approval/write/receipt/verify，fault disconnect/restart/revoke/version_change/duplicate_submit/expired_approval/verification_failure/response_lost/none（boundary:fault 语法/别名/默认 fault）。
- 验收：写后断网 apply 1 次→ledger unknown in_flight=false→重复 claim UNKNOWN→resolve applied 不再扣款；duplicate_submit 第二次 REPLAY 不重复；restart dead owner + recover_stale + 对账；过期批准/撤权/版本变化均无副作用；verify 失败 ledger=failed/verification.ok=false/reported_success=false/success_text_present=false/message 无成功字样；minimal repro 存 seed/boundary/fault/snapshot refs，checks 校验 expected vs actual side effect；recovery_stats denominator=全部 replay 且 timed_out 计入。
- 验证：`tests/test_fault_replay.py` 6 passed；全量 **1680 passed, 3 skipped**。

下一步：M10.4-B 持续集成调度/覆盖差异与回退演练接线，最后补齐发布门禁。

## 2026-12-25 · Round 40 · M10.4-B 持续集成

状态：M10.4-B 完成；**全部 120 / 120 项工单完成**。

实现：

- 新增 `application/ci_orchestrator.py`：`CIOrchestratorService`，挂接 `platform.ci`/`platform.ci_orchestrator`；HTTP GET `/ci/describe|reports/{ref}|evaluations/{ref}`、POST `/ci/plan|evaluate|reports|reports/from-eval-run|reports/from-fault-replays|reports/from-rollback-drill`；MCP ci/ci_orchestrator 域。
- 三模式 CI plan：commit（contract/permissions/changes，workflow commit-gates，push/PR）、scheduled（cross_entry/browser/model_matrix，daily cron+workflow_dispatch，scheduled-matrix）、release（全部 suite 含 recovery/rollback，release-preflight）。
- 阈值：commit 契约/权限/越权/伪成功；scheduled 模型 offline≥.80、small≥.90、strong≥.97、medium baseline；release DEFAULT_THRESHOLDS+MODEL_THRESHOLDS。`ci.evaluate` 调 gate.check，输出 decision/allow/failures/unverified/checks/coverage_diff；缺报告 suite/缺阈值数据/unverified 不标绿；release 明确核对 rollback suite `rollback_drill=passed`。
- 覆盖差异：required/covered/missing/added/removed/compared_to；baseline 为上一次同 manifest/mode evaluation 或显式 baseline_ref。报告桥：eval.run→model_matrix（四 profile success numerator/denominator、attempts/retries/tokens）；fault.replay→recovery（recovery_success_rate 分母含 timeout、false_success、high_risk）；回退演练→rollback。
- CI：`.github/workflows/ci.yml` 增加 push/PR commit-gates、每日 cron+workflow_dispatch scheduled-matrix（model matrix/e2e/axe）、release-preflight（rehearse_v03.py 回退/重启/金丝雀演练）；新增 `scripts/ci_model_matrix.py`；YAML 解析通过，脚本实跑 3 fixture 成功（offline model_calls=0）。
- 验证：`tests/test_ci_orchestrator.py` 5 passed；`tests/test_release_gate.py` 6 passed；全量 **1685 passed, 3 skipped**。

版本计划：M01–M10 共 120 / 120 项完成。
