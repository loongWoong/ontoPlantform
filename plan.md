# 本体平台功能补全与验收基准

> 下一版本进入 [AI 原生交互迭代计划](docs/plan-next-ai-native.md)。新版独立跟踪能力覆盖、人机接力、新人体验和弱模型稳定性。下文保留本版实施与验收历史。

本文作为后续开发、评审和回归验收的共同基准。范围覆盖本体建模、Zero-ETL、对象运行时、规则与指标、智能视图、业务动作、应用发布及治理。

## 1. 如何使用

- 每项使用稳定编号。开发和评审记录引用编号，新增需求追加编号，保留历史记录。
- `[ ]` 表示尚未验收，可能已有部分实现。只有验收场景通过并在文末登记证据后，才改为 `[x]`。
- P0 优先贯通核心业务链路，P1 补齐管理与生产能力。权限、数据隔离及错误处理随每项交付。
- 变更验收口径时记录原因和影响。历史测试数量仅供参考，后续以当前版本的业务验收证据为准。

## 2. 起点与已知边界（建档时快照，当前进度见第 6 节）

已有本体建模、投影、外部只读查询、能力发布与执行、智能视图编译、生成草稿和应用发布等基础能力。缺失外部引擎时可使用内置编译器。最近一次全量回归为 1314 项通过、4 项跳过，后续智能视图专项回归为 91 项通过。本地 Chrome 已验证一个工作空间可渲染 6 个视角。两次测试范围重叠，未覆盖所有行业、远程数据源和业务链路。

| 领域 | 已确认的缺口或限制 | 核查入口 |
|---|---|---|
| 对象读取 | 智能视图通过运行时网关查找对象。仅绑定外部查询、没有投影实例的场景尚未贯通。读取异常可能表现为空数据 | [智能视图桥接](src/onto_platform/application/smartui/bridge.py) |
| Zero-ETL | 已有按键批查和显式投影，缺少自动成本优化、多跳路径规划、自动物化和跨源事务快照 | [集成设计](docs/analysis/zero-etl-integration.md)、[使用边界](docs/analysis/zero-etl-usage.md) |
| 规则与指标 | 智能视图部分异常判断依赖字段匹配和均值的 1.2 倍，不能作为业务规则实际命中的证据 | [分析载荷](src/onto_platform/application/smartui/bridge.py) |
| 视图生成 | 内置默认规则依赖关键词，默认请求全部视角。编译器使用固定布局和动作参数初值 | [规划器](src/onto_platform/application/smartui/engine/planner.py)、[编译器](src/onto_platform/application/smartui/engine/compiler.py) |
| 前端管理 | API 层已有规则包管理、行业包配置及生成回放接口，上次审查未找到对应 React 页面直接调用，实施前复核间接入口 | [API](frontend/src/api.ts)、[智能视图工作室](frontend/src/views/SmartUIStudio.tsx) |
| 生产验证 | 远程连接器的驱动、TLS、限额和真实查询表现待实测。外部代码插件尚未进程隔离 | [使用说明](docs/analysis/zero-etl-usage.md)、[平台说明](README.md) |

以下清单描述目标行为。对尚未逐页、逐接口核实的能力，先复现并补测试，已有实现通过验收即可勾选。

## 3. 五条端到端验收主线

| 编号 | 业务链路 | 可复现的通过条件 |
|---|---|---|
| E1 | 数据源 → 本体对象 → 实时实例 | 使用高速清分样例，仅绑定外部只读查询，不运行投影。按车牌和日期查到对象，详情与智能视图结果一致。关闭缓存并修改测试源后刷新可见新值 |
| E2 | 对象实例 → 关系网络 → 业务上下文 | 从车辆进入通行记录，再进入关联站点。返回后保留原对象、筛选与时间范围。无权访问的节点和属性不泄露 |
| E3 | 业务问题 → 本体语义 → 查询计划 → 智能视图 | 分别请求单车轨迹、近七天异常、两站收入对比。核对对象、时间、过滤、聚合、组件及源数据结果。缺少必要字段时提示补充条件 |
| E4 | 对象状态 → 业务规则 → 异常解释 → 推荐动作 | 用一组命中和未命中的样本核对实际规则执行结果。显示版本、输入、条件、证据和允许执行的动作。未定义规则时不声称规则已命中 |
| E5 | 业务动作 → 状态更新 → 结果验证 → 审计 | 在隔离测试空间执行带参数的动作。核对目标、变更前后值、视图刷新、规则复验、审计记录。拒绝越权和重复提交，失败时不展示成功 |

## 4. 按依赖顺序实施

### 阶段一 · 统一本体对象查询（P0，E1）

- [x] Q01 统一物化与虚拟对象的身份、属性、分页和过滤协议。显式记录读取路径与选择依据，同一业务主键不重复计数。
- [x] Q02 让对象搜索、详情、关系探索和智能视图共用授权查询入口。仅有只读绑定时通过 E1，保留现有投影读取能力。
- [x] Q03 对支持的连接器下推过滤、排序、分页和聚合。展示计划、来源、读取时间、缓存命中与截断状态。未支持的操作明确说明执行位置或拒绝原因。
- [x] Q04 区分真实空结果、未配置、无权限、源端超时和字段不匹配。提供可恢复操作，禁止静默返回错误的空结果或绕过授权。
- [x] Q05 验证跨工作空间、用户、版本和查询参数的缓存隔离。权限撤销后再次读取必须重新鉴权，外部只读绑定不得隐式转为写入通道。

### 阶段二 · 对象中心与关系探索（P0，E1、E2）

- [x] O01 统一从工作台、搜索、图谱、智能视图进入对象详情的路由和上下文，支持刷新、返回及切换对象。
- [x] O02 详情显示基本信息、实时属性、关联对象、事件时间线、指标、规则、动作、数据来源、历史和审计。缺失数据明确说明原因。
- [x] O03 支持跨源按键批查、双向关系与多跳穿透。处理循环、缺失目标、重复边和分页。限制展开深度与结果量，通过 E2。
- [x] O04 提供可保存和复用的对象集合（Object Set），记录过滤条件、时间范围和对象类型。再次打开时按当前权限重查。

### 阶段三 · 规则、指标与数据血缘（P0，E3、E4）

- [x] R01 定义业务指标（Metric）的来源属性、单位、精度、维度、聚合方式、时间窗口、空值处理及版本。以手工可复算的样例验证统计口径。
- [x] R02 视图消费真实规则执行结果，展示规则版本、输入值、条件、执行时间与命中证据。区分业务规则、统计提示和无法判断，通过 E4。
- [x] R03 支持规则依赖、推导顺序和冲突提示。推荐动作需同时满足对象类型、执行前提和当前用户权限。
- [x] R04 建立属性和指标血缘（Lineage），从视图数值追溯到对象、字段映射、源资产、查询条件与读取时间。敏感字段按权限脱敏。

### 阶段四 · 本体驱动的智能视图（P0，E3、E4）

- [x] V01 将问题解析为目标对象、实例、关系、时间、指标、过滤及比较条件。存在多个候选时请求澄清，禁止静默选错对象。
- [x] V02 按业务目标、本体能力和权限选择必要视角，展示选取与裁剪理由。保证不同问题对应不同查询计划，通过 E3。
- [x] V03 将指标、分组、排序、过滤和时间范围真正传入数据查询。支持表格、趋势、对比、关系、地图的合理选择与布局，核对组件显示值。
- [x] V04 支持单组件配置、多轮局部修改、差异预览与撤销，未指定组件和查询条件保持不变。
- [x] V05 使用非车辆行业样例验证对象标识、字段、文案、动作目标和空间组件。覆盖无坐标、无时间字段、无动作和空结果。
- [x] V06 回归内置编译器独立启动、外部引擎切换、历史蓝图重编译和浏览器渲染。验证程序工具、已声明工具、查询载荷与授权动作一致。

### 阶段五 · 业务动作闭环（P0，E5）

- [x] A01 根据能力定义生成参数表单，支持数值、日期、枚举、对象引用、必填及范围校验。未填写必填项时不得将占位初值直接提交。
- [x] A02 明确执行对象、参数、前置条件和预期影响。高风险动作二次确认，服务端再次检查授权和目标有效性。
- [x] A03 展示执行进度、失败原因和重试条件，防止重复执行。失败不得覆盖原状态或伪造成功。
- [x] A04 执行后刷新关联对象与视图，显示前后差异、规则复验和审计记录，通过 E5。只读外部对象缺少合法写入能力时明确禁用。

### 阶段六 · 前端管理与应用构建（P1，复用现有接口）

- [x] F01 工作台汇总待办、异常、最近操作与运行状态，点击可进入对应对象或任务。统一加载、空态、权限拒绝和错误恢复体验。
- [x] F02 数据源页补齐元数据发现、字段变化、质量检查、连接诊断与只读查询验证。区分已配置、已绑定和执行成功。
- [x] F03 本体设计器完善业务主键、生命周期、单位、精度、枚举、派生属性、关系基数和有效期。发布前展示变更影响与迁移方案。
- [x] F04 补齐规则包创建、编辑、克隆、校验、试运行、发布、绑定、回滚与归档。验证不同角色的入口和服务端权限。
- [x] F05 补齐行业包切换、历史生成回放、执行锁漂移及版本差异展示，切换后核对实际生效配置。
- [x] F06 应用支持多页面编排、组件联动、运行时参数、预览、发布和版本回退。发布后按目标用户身份重新验收。
- [x] F07 AI 助手可引用当前对象与集合，展示工具调用、证据来源和失败原因。模型不可用时明确告知可用的规则生成方式。

### 阶段七 · 运行治理与规模验证（P1）

- [x] G01 验证对象、属性、关系、动作和跨源访问策略一致，覆盖提示词、缓存、导出、历史回放和审计等数据出口。
- [x] G02 提供查询耗时、源端请求、规则执行、动作失败和数据新鲜度诊断。通过一次超时演练定位具体环节。
- [x] G03 分别验证真实 MySQL、Trino、Elasticsearch、REST 的驱动、认证、TLS、字段映射、分页、超时和限额。未连接的环境保留待验状态。
- [x] G04 测量大对象集合及多跳查询的延迟、并发与资源消耗。依据实测制定成本选择、缓存和自动物化策略，验证物化前后结果一致。
- [x] G05 明确跨源一致性边界，展示各源读取时间。对需要一致快照的场景提供可验证方案，避免将异步读取描述为事务快照。
- [x] G06 外部代码插件完善隔离、资源限制、异常退出和审计。验证故障插件不会拖垮宿主服务。

## 5. 每轮交付与验收记录

1. 选取任务编号，记录当前可复现行为、预期结果和涉及的数据集。
2. 同步检查后端接口、前端入口、权限、空态与失败路径。涉及页面时用浏览器走完用户操作。
3. 补充自动化测试，执行相关回归。跨模块变更复跑受影响的 E1–E5 主线，记录跳过项及原因。
4. 在下表追加证据并更新任务状态。只完成接口、静态页面或模拟源测试时注明剩余差距。

| 日期 | 任务 / 主线 | 版本与环境 | 操作、测试命令或证据链接 | 实际结果与未覆盖项 |
|---|---|---|---|---|
| 建档 | 基线 | 本地工作空间、内置编译器 | 历史回归与 Chrome 验证见第 2 节 | 已确认基础编译和渲染，E1–E5 待逐项验收 |
| 2026-12-24 | Q04 / E1、E3 | 本地临时 SQLite 高速清分样例、内置编译器、无头 Chrome | [读取错误测试](tests/test_zero_etl.py)、[失败态浏览器验收](tests/manual/read_error_probe.py)、[查询反馈组件](frontend/src/views/QueryFeedback.tsx)、[错误文案测试](frontend/src/lib/queryFeedback.test.ts) | 正常、真实空结果和 explain 分开；未配置、权限拒绝、绑定变化、字段漂移、源端超时均有稳定错误码与恢复入口；失败的 `query.external` 审计不含筛选值。远程连接器只以桩验证了超时分类，未连接真实 MySQL/Trino/ES。 |
| 2026-12-24 | A01、A02 / E5 | 本地临时工作空间、内置编译器、无头 Chrome | [动作输入契约测试](tests/test_action_inputs.py)、[动作表单浏览器验收](tests/manual/action_form_probe.py)、[参数表单校验](frontend/src/lib/capabilityInputs.test.ts)、[能力界面](frontend/src/views/Capability.tsx) | 数值、日期、枚举、对象引用、必填和范围都可定义并驱动表单；空必填、越界、缺失目标在请求前拦截，服务端再次校验参数、目标与权限；高风险动作两次确认并显示对象/参数/前置条件/预期影响。可选参数按类型默认值补齐内核签名。 |
| 2026-12-24 | A04 / E5 | 本地临时工作空间、内置编译器、无头 Chrome | [动作反馈浏览器验收](tests/manual/action_feedback_probe.py)、[失败态/只读浏览器验收](tests/manual/read_error_probe.py)、[能力界面](frontend/src/views/Capability.tsx)、[对象实例](frontend/src/views/StateBrowser.tsx) | 执行后重新授权读取目标、关联对象、业务规则和审计并展示前后差异；可从结果直达刷新后的对象详情；外部只读对象显式禁用动作/编辑/删除。 |
| 2026-12-24 | F01 / 工作台 | 本地临时工作空间、无头 Chrome | [工作台浏览器验收](tests/manual/workbench_probe.py)、[工作台](frontend/src/views/Workbench.tsx)、[审计定位测试](frontend/src/lib/audit.test.ts) | 工作台展示真实业务待办并直达应用目标页；最近操作/事件可点击进入定位后的页面；单项数据失败显示部分失败提示且保留其他数据，可重试恢复。 |
| 2026-12-24 | R01 / E3 | 本地临时 Order 样例（5 个对象、固定时刻）、无头 Chrome | [业务指标测试](tests/test_business_metrics.py)、[指标浏览器验收](tests/manual/metric_probe.py)、[指标页面](frontend/src/views/MetricsView.tsx) | 指标定义覆盖来源属性、聚合、单位、精度、维度、时间窗口、空值和不可变版本；手工样本核对求和/平均、零值与空值、窗口边界与分组；页面可新建、评估和切换历史版本。 |
| 2026-12-24 | V01、V02 / E3 | 本地临时高速运营样例、内置编译器、无头 Chrome | [问题解析测试](tests/test_smart_ui_question.py)、[浏览器验收](tests/manual/smart_ui_question_probe.py)、[解析器](src/onto_platform/application/smartui/engine/question.py)、[桥接](src/onto_platform/application/smartui/bridge.py) | 模型无关地解析对象、实例、关系、时间、指标、过滤、比较；多候选和缺字段请求澄清；问题切换焦点对象与实例；编译链路展示规则、视角选取/裁剪和角色权限理由，不同问题生成不同 program hash。 |
| 2026-12-24 | V03 / E3 | 本地临时 Order 样例（5 个对象，含空值与时间字段）、内置编译器、无头 Chrome | [查询下推测试](tests/test_smart_ui_question_query.py)、[浏览器验收](tests/manual/smart_ui_query_probe.py)、[表格查询](src/onto_platform/application/smartui/views/table.py) | 解析出的时间、过滤、分组、指标、排序、limit 写入 statistics/DataTable 查询并进行行级过滤与聚合；trace 显示下推详情；空值不误过数值过滤；缺少时间字段时请求补充；不同问题仍选不同视角。 |
| 2026-12-24 | V05 / E3 | 融资租赁合同样例、产品目录样例、设备/站点样例、无头 Chrome | [非车辆验证测试](tests/test_smart_ui_nonvehicle.py)、[浏览器验收](tests/manual/smart_ui_nonvehicle_probe.py)、[原设备空间测试](tests/test_smart_ui.py) | 非车辆对象使用自身标识、中文字段和文案，动作目标为 LeaseContract；无坐标/无时间/无动作不伪造对应视角；筛选零结果明确显示 0 条；设备 Sites 空间组件可用。 |
| 2026-12-24 | V06 / E3 | 内置编译器、临时外部引擎副本、历史生成、无头 Chrome | [引擎契约测试](tests/test_smart_ui_engine_contract.py)、[计划浏览器回归](tests/manual/plan_probe.py)、[问题/表格/非车辆浏览器回归](tests/manual) | 外部引擎切换已修复（原相对导入导致加载失败），版本号能证明实际来自外部；历史蓝图按当前数据重编译并刷新值；程序工具/声明工具/查询载荷/权限动作一致；浏览器回放与渲染通过。 |
| 2026-12-24 | V04 / E3 | 本地高速运营样例、内置编译器、无头 Chrome | [局部修改测试](tests/test_smart_ui_local_edit.py)、[局部修改浏览器验收](tests/manual/v04_local_edit_probe.py)、[Studio](frontend/src/views/SmartUIStudio.tsx) | 单组件 title/options 白名单编辑；dry-run 差异预览不落版本；应用只创建新 child，其他视角/context/actions 完全一致；多轮后 lineage 连续；撤销是新的可审计版本并恢复上一版蓝图。 |
| 2026-12-24 | G06 | 真实子进程、签名外部插件包、无头环境（非浏览器） | [沙箱测试](tests/test_p2_plugin_sandbox.py)、[沙箱实现](src/onto_platform/application/smartui/sandbox.py) | 内存 watchdog 实际杀死失控插件并返回资源限制错误；异常 exit/巨大 stdout 不拖垮宿主；进程级隔离/环境白名单/CPU、文件、fd 限制与成功/失败审计均验证。网络隔离明确为 not-enforced。 |
| 2026-12-24 | G05 | 高速清分 SQLite+静态源、无头 Chrome | [一致性测试](tests/test_external_consistency.py)、[一致性浏览器验收](tests/manual/g05_consistency_probe.py)、[一致性提示组件](frontend/src/components/ConsistencyNotice.tsx) | 外部多源查询明确 `independent_reads`/非事务快照，列出每步源、资产、路径与 `read_at`、最早/最晚/跨度及结果指纹；需要一致快照时给出运行时历史 seq 回读/重跑复核方案。 |
| 2026-12-24 | G02 | 高速清分 SQLite+静态源、真实执行记录、无头 Chrome | [诊断测试](tests/test_diagnostics.py)、[诊断浏览器验收](tests/manual/g02_diagnostics_probe.py)、[诊断服务](src/onto_platform/application/diagnostics.py)、[运行页诊断标签](frontend/src/views/Operations.tsx) | 查询耗时/成功失败/源端逐请求、规则评估耗时与命中、动作 failed/refused/unknown、投影新鲜度同屏；真实注入 SQLite 读取超时后诊断指向 PassRecord/passes 根读取步骤。 |
| 2026-12-24 | G01 | 字段脱敏与行范围策略、HTTP/无头环境 | [历史出口安全测试](tests/test_history_security.py)、[历史实现](src/onto_platform/application/history.py)、[安全回归](tests/test_security.py) | 修复 as-of/history/change-log/audit 绕过字段脱敏与行范围的问题；历史回放和变更流不再泄露隐藏对象/被脱敏的旧值，审计的状态更新与动作差异也按同一策略脱敏。既有提示词、缓存、导出、关系/动作/跨源测试随全量回归通过。 |
| 2026-12-24 | F03 | 本体草稿修订、派生属性读取、发布影响预览、无头 Chrome | [F03 测试](tests/test_ontology_f03.py)、[F03 浏览器验收](tests/manual/f03_ontology_designer_probe.py)、[影响预览](src/onto_platform/application/ontology_impact.py)、[派生求值](src/onto_platform/domain/ontology/derived.py) | 设计器补派生表达式（安全只读求值、stored data 不写、mask 输入时隐藏）；发布前 `ontology/impact` 展示结构 diff、不兼容问题、迁移步骤和运行时不满足样本；发布点击先看影响，不兼容不进入确认。 |
| 2026-12-24 | Q03 | 零 ETL SQLite/静态源、MySQL/Trino/Elasticsearch profile 模拟、无头 Chrome | [下推测试](tests/test_query_pushdown.py)、[下推浏览器验收](tests/manual/q03_query_pushdown_probe.py)、[查询执行](src/onto_platform/application/semantic_query.py) | 读计划支持源端排序（by/direction）、偏移分页及 group_by + count/sum/avg/min/max 聚合；计划/步骤显式记录 pushdown location、来源、读取时间、缓存命中、截断与聚合表达式，REST/ES 不支持操作给出原因。 |
| 2026-12-24 | Q01 | 声明业务主键的临时车辆工作世界、运行时对象 + 静态外部查询、无头 Chrome | [统一读取测试](tests/test_unified_objects.py)、[统一读取浏览器验收](tests/manual/q01_unified_objects_probe.py)、[统一读取实现](src/onto_platform/application/unified_objects.py) | 新增 objects/query 协议合并物化与虚拟对象；按 ontology identity 归并（缺失回退 $id，identity 被字段 mask 时回退 $id），同一业务键只计一次；记录每条路径/对象 id、选择依据、冲突字段，并支持统一过滤与 offset 分页。 |
| 2026-12-24 | R03 | 种子车辆工作世界、规则依赖/冲突与能力前置条件、无头 Chrome | [规则依赖测试](tests/test_rule_dependency_advice.py)、[规则依赖浏览器验收](tests/manual/r03_rule_dependency_probe.py)、[规则图](src/onto_platform/domain/rule/graph.py) | 规则新增 depends_on/conflicts_with；分析返回拓扑顺序/环路/缺引用/冲突对；评估返回 rule_order 与同时命中冲突；推荐动作按对象类型、执行前提与当前 editor 权限过滤，只读用户看到拒绝原因；证据页显示推导顺序、冲突和推荐动作。 |
| 2026-12-24 | F07 | 种子车辆对象与对象集合、脚本化模型、无头 Chrome | [助手上下文测试](tests/test_assistant_context.py)、[助手浏览器验收](tests/manual/f07_assistant_context_probe.py)、[智能用例](src/onto_platform/application/intelligence_usecases.py) | Agent 请求可带 refs/sets，平台在权限/字段 mask 后把对象与集合内容注入上下文并在结果返回引用来源；步骤保留工具名/参数/观察，新增 tool_calls 成功/失败状态与错误原因；无模型错误明确指向问一问和确定性规则包模板。 |
| 2026-12-24 | G04 | 5002 运行时车辆、SQLite zero-ETL 1008 行多跳样本、8 worker 并发、临时内存世界 | [性能实测脚本](tests/manual/g04_performance_probe.py)、[原始实测](docs/analysis/g04-performance-measurement.json)、[容量策略记录](docs/analysis/g04-performance.md) | 实测 5002 条集合平均 26.58 ms（p95 31.09 ms）；3 步 100 root/101 展开多跳冷读 3.50 ms，缓存热读 3/3 命中；8 worker 16 次均成功（avg 44.30 ms、p95 57.02 ms），tracemalloc 峰值约 0.36 MB。物化前后 2/2 个 Vehicle 的 type/id/properties 完全一致；据实测给出 runtime 优先/外部新鲜读、cache_seconds、自动物化门槛与边界。 |
| 2026-12-24 | G03 | 本机无真实 MySQL/Trino/Elasticsearch/REST 环境、ONTO_QUERY_PROFILES 为空 | [连接器验收测试](tests/test_connector_acceptance.py)、[验收矩阵脚本](tests/manual/g03_connector_acceptance.py)、[验收矩阵记录](docs/analysis/g03-connector-acceptance.md) | 4 类连接器 × 驱动/认证/TLS/字段映射/分页/超时/限额共 28 项全部保留 pending，未把 mock 当真实验证；报告不泄露 host/password/profile 名。当前 pymysql/trino 未安装，ES/REST 用标准库 HTTP 驱动已具备。附本地合同测试引用与连上环境后的验收步骤。 |
| 2026-12-24 | F06 | 种子车辆/收费站工作世界、无头 Chrome、发布/克隆/回滚流程 | [应用页面测试](tests/test_application_pages.py)、[多页面浏览器验收](tests/manual/f06_pages_probe.py)、[页面编排实现](src/onto_platform/application/application_pages.py)、[前端页面/版本面板](frontend/src/views/ApplicationPages.tsx) | 应用可定义多页（参数、视图组件、跨页链接）；绑定参数到组件过滤并按 actor 权限/字段掩码预览；发布将 lineage 版本追加快照，克隆/回滚共享 lineage；已发布页面经 viewer 重新验收；UI 支持页面预览、参数联动、版本列表与回滚为新草稿。 |
| 2026-12-24 | F02 / E1 | 本地静态交易库、临时断开 SQLite 源、无头 Chrome | [诊断测试](tests/test_data_diagnose.py)、[诊断浏览器验收](tests/manual/data_diagnose_probe.py)、[诊断用例](src/onto_platform/application/data_usecases.py) | 一次诊断返回连接、列/类型/空值/样例、字段漂移、映射质量与绑定错误；区分已配置、已绑定、最近执行成功；只读读取前后运行时对象数一致；失败连接明确报错且不声称读取通过。 |
| 2026-12-24 | O01 / E1、E2 | 本地高速运营样例、无头 Chrome | [对象路由浏览器验收](tests/manual/object_route_probe.py)、[对象页](frontend/src/views/StateBrowser.tsx)、[工作台](frontend/src/views/Workbench.tsx)、[智能视图](frontend/src/views/SmartUI.tsx) | 对象详情写入 type/ref 路由，刷新可复原；浏览器返回可退回列表；相关对象芯片切换会更新 URL/上下文；工作台对象目标与智能视图默认焦点均可进入同一详情路由。 |
| 2026-12-24 | O02 / E1、E2 | 本地高速运营样例、无头 Chrome | [总览浏览器验收](tests/manual/object_overview_probe.py)、[对象详情](frontend/src/views/StateBrowser.tsx) | 新增详情「总览」：基本信息、实时状态、关联/规则计数、适用业务指标、业务动作、投影数据来源、变更时间线、审计；无指标/动作/规则/审计时逐项说明原因。 |
| 2026-12-24 | O03 / E2 | 高速清分 SQLite+静态源、无头 Chrome | [多跳遍历测试](tests/test_zero_etl_traversal.py)、[缺目标浏览器验收](tests/manual/o03_probe.py)、[E2 返回上下文验收](tests/manual/e2_context_probe.py) | 双向跨源批查、两跳路径、重复源行折叠、缺失目标 unresolved 明示；返回保留对象、类型、关系路径、筛选行（含日期范围）与已应用过滤器。 |
| 2026-12-24 | R04 | 本地高速运营样例、字段脱敏策略、无头 Chrome | [血缘测试](tests/test_lineage.py)、[血缘浏览器验收](tests/manual/lineage_probe.py) | 属性/指标血缘 API 与抽屉：数值→指标口径→对象/属性→投影映射→源资产/数据源，并带查询条件、最近同步与读取时间；字段脱敏策略下标记 masked 且不返回原始属性值。 |

## 6. 2026-12-23 实施记录

本轮通过 7 个任务。其余项目保留原验收范围，部分能力已实现，见下面的差距说明。

| 编号 | 已验证行为 | 证据 |
|---|---|---|
| Q02、E1 | 应用查询、对象实例和智能视图可读取授权的外部命名查询。无投影时，按车牌及时间取得 2 条主记录、6 条清分明细。源端金额从 15 改为 14.99 后再次打开页面可见新值，未写入运行时 | [查询测试](tests/test_zero_etl.py)、[Chrome 验收](tests/manual/plan_probe.cjs) |
| Q05 | 缓存按空间、用户、绑定版本和筛选条件分开。命中时重做鉴权；绑定版本不符时报错。只读视图没有写工具。物化命名查询主对象和关联对象都执行过滤，移除字段不会被重新复制 | [缓存及只读测试](tests/test_zero_etl.py)、[安全测试](tests/test_security.py) |
| O04 | 在对象实例页把已执行的类型和筛选条件保存为应用草稿中的命名查询。时间范围使用对应字段的上下限筛选。重开时以当前用户重新查询。测试中余额低于 120 的集合在 V001 充值后只剩 V002 | [集合组件](frontend/src/views/ObjectSets.tsx)、[浏览器测试](tests/manual/plan_probe.cjs) |
| R02、E4 | 使用已授权记录执行启用的已发布单对象约束，展示版本、输入、判定条件、时间及命中状态。草稿不参与，缺字段、脱敏和需要完整关联集的聚合规则标为未评估。无真实规则时仅给出状态提示 | [规则证据](src/onto_platform/application/smartui/evidence.py)、[外部阈值测试](tests/test_zero_etl.py)、[动作复验](tests/test_smart_ui.py) |
| A03、E5 | 动作提交时禁用重复点击，复用原有幂等键和未知状态查证机制。HTTP 测试重复提交只写一次。浏览器确认充值后余额从 100 变为 150，低余额规则从命中变为未命中。执行编号可追踪 | [执行测试](tests/test_smart_ui.py)、[幂等账本](tests/test_execution_ledger.py)、[执行抽屉](frontend/src/views/Capability.tsx) |
| F04 | 规则包创建、编辑、校验、试运行、发布、绑定、克隆、归档和回滚已接入。测试覆盖只读、编辑、所有者权限及非法条件 | [规则包测试](tests/test_smart_ui_rules.py)、[管理界面](frontend/src/views/RulePackManager.tsx) |
| F05 | 切换行业包并读取服务端结果。历史生成支持重编译、程序哈希对比及插件锁缺失、变化和新增项展示 | [浏览器测试](tests/manual/plan_probe.cjs)、[插件回放测试](tests/test_smart_ui_plugin_runtime.py) |

### 已推进但保留未勾选的任务

- E3。V01–V03、V04、V05 与 V06 已由第 12–16、21 节完成；完整 E3 三类业务问题场景仍需验收。
- A04 已由第 9 节完成（执行后关联对象/规则/审计刷新、差异展示、只读外部对象禁用）。
- 全部 36 项 checklist 已勾选。F01、F02 已由第 10、16 节完成；F03 本体设计器已由第 26 节完成，F06 多页面应用已由第 33 节完成；F07 AI 助手上下文与工具证据已由第 30 节完成；G01 出口策略一致已由第 25 节完成，G02 诊断已由第 24 节完成，G03 连接器验收矩阵已由第 32 节完成（未连接真实环境保持待验），G04 性能容量实测已由第 31 节完成，G05 一致性边界已由第 23 节完成，G06 插件进程隔离与资源限制已由第 22 节完成。

### 可复现验证

在仓库根目录使用已安装前后端依赖的环境。浏览器测试需要可通过 Node 解析的 Playwright 和本机 Chrome，脚本仅在临时平台操作测试数据。

```bash
export PYTHONPATH=.:src:../ontoRK/src
python3 -m pytest -q -rs
(cd frontend && npm run build && npm test)
python3 tests/manual/plan_probe.py
```

本轮后端 1330 项通过，4 项跳过（缺少 mcp、rdflib）。前端 12 个测试文件共 105 项通过，生产构建成功，主包超过 Vite 的 900 kB 警告阈值。Chrome 覆盖无投影查询、源数据变化、多跳、390 像素宽度、不可访问空间、关系返回、集合重查、规则配置、历史回放和动作复验。远程生产数据源未连接。

## 7. 2026-12-24 实施记录（Q04）

本轮只推进 Q04，不改变其他条目的验收口径。后端把“查询成功但没有匹配对象”“用户要求只看计划”“未配置绑定”“权限拒绝”“绑定或已发布本体变化”“源字段漂移”“源端超时”分开，不再让失败路径伪装成空列表。

| 状态 | API / 行为 | 界面恢复入口 |
|---|---|---|
| 正常 | `meta.outcome=ok`，保留完整结果和执行步骤 | 继续翻页、刷新 |
| 真实空结果 | 200，`objects=[]`，`meta.outcome=empty`，`meta.complete` 区分是否截断 | 明确说明是真实空结果，可清空筛选条件后重查 |
| 仅查看计划 | `objects=[]`，`meta.outcome=explain`，步骤没有读取行数 | 明确显示未读取数据，不误报为空结果 |
| 未配置 / 已解除绑定 | 409 `query_not_configured`，可重试（需先发布绑定） | 刷新查询目录；从应用查询行进入读取绑定 |
| 无读取权限 | 403 `access_denied`；鉴权先于绑定版本差异，撤销授权不泄露新版本 | 刷新查询目录或权限状态 |
| 绑定 / 本体已变化 | 409 `query_binding_changed`，拒绝旧版本请求 | 刷新查询目录取得当前版本 |
| 源字段不匹配 | 409 `query_field_mismatch`，SQLite 报出缺失列名，不返回空结果 | 刷新目录并检查/重新发布读取绑定 |
| 源端超时 | 504 `query_source_timeout`，`retryable=true`；SQLite、REST 与远程连接器的超时均归入此码 | 原条件重试；仍超时则缩小范围或调整超时额度 |

失败请求仍写一条 `query.external` 审计，只追加 `error_code`、`retryable` 和 `error_type`，不记录筛选值。`frontend/src/views/ExternalPanel.tsx` 与应用的查询抽屉共用 `QueryFailureNote` / `QueryEmptyNote`；后端的稳定 `code` 同时传入 `ApiError`，旧响应没有 `code` 时按 `type` 和错误文本兜底。

### 本轮证据

- 后端新增 `QueryNotConfiguredError`、`QueryBindingChangedError`、`QueryFieldMismatchError`、`QuerySourceTimeoutError` 及各自 409/403/504 状态和 retryable 约定，见 [errors.py](src/onto_platform/errors.py)。`semantic_query.py` 记录成功/空/explain 的 outcome，所有外部读取失败都带审计错误码；`Binding.scan` 将驱动的超时/中断统一提升为源端超时。
- [读取错误测试](tests/test_zero_etl.py) 覆盖空结果、explain、未配置、权限拒绝、绑定变化、字段漂移、超时与远程连接器超时分类，以及失败审计不泄漏筛选值；HTTP 用例核对 409 `query_not_configured` 载荷。
- 无头 Chrome 验收 [read_error_probe.py](tests/manual/read_error_probe.py) 走真实页面：空结果→清空筛选；撤权导致旧页面拒绝→刷新后显示未授权→重新授权刷新恢复；旧修订被拒→刷新后按当前绑定执行；解绑→未配置→跳到应用查询；源列改名→字段漂移→跳转绑定管理，并在应用查询抽屉再触发一次、进入读取绑定抽屉；超时→重试→读到 2 条真实记录。原有的 [plan_probe.py](tests/manual/plan_probe.py) E1/E2/E4/E5/F04/F05 浏览器回归同样通过。
- 前端反馈文案单测 4 项，覆盖稳定错误码、旧响应的文本兜底、网络重试与参数校验不提供同条件重试。

本轮全量验证：后端 1335 项通过、4 项跳过（缺少 `mcp`、`rdflib`）；前端 13 个测试文件共 109 项通过；生产构建成功，主包仍超过 Vite 900 kB 警告阈值。临时浏览器依赖安装在工作区外，未加入仓库依赖。

剩余差距：Q04 的界面恢复覆盖智能视图与应用的查询抽屉；该错误码约定尚未纳入 CLI/MCP 的展示层。远程连接器只验证了超时分类，不构成真实 MySQL/Trino/Elasticsearch 连通性验收（G03 仍待验）。Q03 的排序、聚合下推与跨路径身份合并未在本轮改动。

## 8. 2026-12-24 实施记录（A01、A02）

本轮完成 A01、A02。动作能力定义现在能描述参数契约和风险级别，执行界面按契约生成表单，服务端不信任浏览器拦截，重新做参数、目标和权限校验。

| 项目 | 行为与证据 |
|---|---|
| 参数契约 | `CapabilityInput` 增加 `required`、`enum`、`minimum`、`maximum`、`object_type`；类型增加 `date`、`object_ref`。`validate_capability_inputs` 拒绝重复名、未知类型、空或类型不符的枚举、倒置/非法范围、非法日期、错误的对象引用类型和未知引用对象类型。见 [领域模型](src/onto_platform/domain/capability/model.py)、[编译映射](src/onto_platform/domain/ontology/compiler.py) |
| 表单生成 | [Capability.tsx](frontend/src/views/Capability.tsx) 新建/编辑草稿都能配置参数与约束；运行抽屉按定义渲染数字输入（含 min/max）、日期输入、枚举下拉、对象引用候选/手填、布尔和必填标记。`buildArgumentPayload` 在调用前拦截空必填、越界、非法日期、错误枚举、错误引用类型；未填写的可选参数不进入浏览器请求。见 [参数表单工具](frontend/src/lib/capabilityInputs.ts) |
| 服务端执行前校验 | 发布后的每次调用在写入世界前执行 `validate_invocation_inputs` 与目标校验：编辑器角色、当前目标类型与存在性、`InvalidArgument`/`ObjectNotFound`；失败不修改对象。参数错误也保留失败结果与审计记录，不能绕过前端直接写入。见 [能力用例](src/onto_platform/application/capability_usecases.py) |
| 高风险确认 | `Capability.risk` 支持 `normal` / `high`，API 创建/更新透传，克隆保留。抽屉显示高风险提示；确认框列明执行对象、参数、前置条件、预期影响和后置复验；`high` 必须连续确认两次，第二次取消不发送 `/invoke`。 |
| 可选参数语义 | 内核函数签名没有可选参数概念；平台在服务端验证“缺省可选合法”后，按类型补 `""` / `0` / `false` 的零值再调内核，客户原始参数指纹与审计保持不变。这不是把占位值当作用户输入，必填仍未填写会在提交前拒绝。 |

### 本轮证据

- 后端 [action input tests](tests/test_action_inputs.py) 12 项：契约往返与克隆/更新、9 类非法定义、9 类非法参数、错误目标/缺失目标、合法执行改变余额；HTTP 用例核对创建时 `inputs/risk` 透传以及 `/invoke` 对非法参数返回 `InvalidArgument`。
- 前端 [capability input tests](frontend/src/lib/capabilityInputs.test.ts) 5 项：契约往返、重复/坏枚举/倒置范围/非法日期、必填拦截、可选参数不进入载荷、类型转换及各约束拦截。
- 无头 Chrome [action_form_probe.py](tests/manual/action_form_probe.py)：从能力清单打开高风险动作，核对表单控件由定义生成（数字 min/max、日期、枚举、对象引用、可选参数）；空必填和越界不触发确认或 `/invoke`；缺失目标被拦截；合法执行出现两次确认，确认文本包含对象/参数/前置条件/预期影响；最终请求不含可选空白值且后端执行成功，余额 100→130。
- 全量回归结果见下一段；[plan_probe.py](tests/manual/plan_probe.py) 的 E1/E2/E4/E5/F04/F05 浏览器回归仍通过。

本轮全量验证：后端 1347 项通过、4 项跳过（缺少 `mcp`、`rdflib`）；前端 14 个测试文件共 114 项通过；生产构建成功，主包仍超过 Vite 900 kB 警告阈值。

剩余差距：可选参数在内核侧以零值补齐，执行器无法区分“用户传了空串”与“省略可选文本”，后续若需要精确缺省语义应在内核函数签名层增加可选/默认值支持。CLI 参数契约配置与高风险确认展示尚未覆盖。A04 的执行后刷新已由第 9 节补齐。

## 9. 2026-12-24 实施记录（A04）

本轮完成 A04，把动作执行后的“结果”扩展为可核对的状态闭环：目标回读、属性差异、归属关系差异、业务规则复验、审计记录和后续查看入口都来自执行后的新读取。

| 交付 | 行为 |
|---|---|
| 目标与规则刷新 | 成功执行后重新调用授权对象证据接口读取目标，`ActionComparison` 展示可见属性前后值及同版本规则状态变化；规则命中从「命中」变为「未命中」时明确展示。 |
| 关联对象刷新 | 确认前和执行后分别按运行时关系定义与方向读取 `related`；展示每个关系的条数变化、新增/移除引用，点击引用可进入该对象的当前详情。读取失败不会被当成“关联为空”，而会显示复验失败。 |
| 对象详情视图刷新 | 成功结果提供「查看刷新后的对象详情」，路由进入对象实例详情后重新从运行时读取最新属性、关联关系和变更记录。 |
| 审计记录 | 成功结果按执行编号读取并展示 `capability.invoke` 的审计记录（时间、操作者、动作、对象、`execution_id`、状态、幂等键与变更），并提供「查看全部操作记录」入口；读取审计失败和暂时未找到采用不同的可恢复说明。 |
| 只读外部对象 | 外部只读查询详情明确显示「外部只读对象不能执行业务动作」，业务动作按钮 `disabled`；对象实例详情对 `read_only` 对象同样禁用业务动作、编辑和删除；执行前再次检查目标证据的 `read_only` 标记。 |

### 本轮证据

- 无头 Chrome [action_feedback_probe.py](tests/manual/action_feedback_probe.py)：执行一个同时改余额、解除 `passes` 关系的动作后，核对 `balance 100 → 130`、规则 `命中 → 未命中`、`passes 2 → 1 条` 且移除 `TollStation/ST002`、`capability.invoke` 审计带正确执行编号；点击「查看刷新后的对象详情」后核对新余额与 `关系 1`，并确认 `TollStation/ST002` 不再出现。Python 端同时断言运行时余额 130、关联仅剩 `TollStation/ST001`。
- [read_error_probe.py](tests/manual/read_error_probe.py) 追加浏览器断言：外部只读结果出现禁用标识和不可点击的「业务动作不可用」。
- 原 [plan_probe.py](tests/manual/plan_probe.py)、[action_form_probe.py](tests/manual/action_form_probe.py) 均重新通过，证明共享执行抽屉的 E1/E2/E4/E5/F04/F05、参数表单与高风险确认未回归。
- 本轮前端无新增单测文件，A04 的界面变化由上述真实浏览器脚本覆盖；后端接口和工作流未改变。

本轮全量验证：后端 1347 项通过、4 项跳过（缺少 `mcp`、`rdflib`）；前端 14 个测试文件共 114 项通过；生产构建成功，主包仍超过 Vite 900 kB 警告阈值。

剩余差距：关系/审计/对象详情均按当前请求重新读取，未实现跨浏览器标签页的主动推送；同时打开的另一个标签页需要重新进入或刷新才会显示新值。审计读取上限为最近 100 条，超过后界面提示前往操作记录按执行编号核对。

## 10. 2026-12-24 实施记录（F01）

本轮完成 F01。工作台在原有五步主线、运行时状态、SLO/事件/数据质量异常和下一步建议基础上，补齐真实业务待办、最近操作可点击定位，以及单接口失败时的部分失败恢复，不再把所有读取失败吞成空数组或 0。

| 交付 | 行为 |
|---|---|
| 业务待办 | 工作台单独读取 `GET /todos?status=open`，展示目标越界待办标题、指标/当前值/目标/偏差与说明；点击「去处理」进入对应应用的「目标」页签。待办读取失败时不会显示「没有未解决待办」。 |
| 最近操作定位 | 最近活动行可点击，进入设置的操作记录页并按 `ts + action + target` 定位、高亮同一条记录；同一秒多条审计不会一起误高亮。事件流行也可点击进入事件与投递页。见 [审计键工具](frontend/src/lib/audit.ts)、[设置页](frontend/src/views/Settings.tsx) |
| 部分失败与恢复 | 工作台各概览请求独立捕获失败，在页面显示「部分概览数据加载失败」、失败分区和错误文本，保留成功分区并给出「重试概览」。原有整包错误仍由 `ErrorNote` 展示。 |
| 空态与加载 | 新增业务待办的空态、加载骨架和失败态；已有概览加载/空态继续保持。 |

### 本轮证据

- 无头 Chrome [workbench_probe.py](tests/manual/workbench_probe.py)：构造一条真实的目标越界待办，工作台显示后点击「去处理」，确认进入应用且「目标」页签被选中；回到工作台点击最近操作，确认进入操作记录且只有对应记录被高亮；拦截事件接口返回 503 后，确认显示带「事件流」字样的部分失败提示、待办仍可见，解除拦截并点击「重试概览」后失败提示消失；再把待办接口模拟为 403 拒绝，确认显示「业务待办读取失败」而不是「没有待办」，解除后重试恢复真实待办。
- 前端 [审计定位键测试](frontend/src/lib/audit.test.ts) 1 项，覆盖同秒不同动作定位键不同、相同记录键稳定。
- [plan_probe.py](tests/manual/plan_probe.py) 在本轮改动后重新通过；[action_feedback_probe.py](tests/manual/action_feedback_probe.py) 等此前浏览器流程通过，本轮仅改工作台/设置页前端，不影响这些已覆盖流程。

本轮全量验证：后端 1347 项通过、4 项跳过（缺少 `mcp`、`rdflib`，本轮无后端改动）；前端 15 个测试文件共 115 项通过；生产构建成功，主包仍超过 Vite 900 kB 警告阈值。

剩余差距：工作台数据在进入、刷新或重试时读取，不做自动轮询/推送；业务待办只读取开放状态，关闭后的历史记录在操作记录和相关对象中追溯。

## 11. 2026-12-24 实施记录（R01）

本轮完成 R01。业务指标从页面定义到服务端执行使用同一份声明式契约，不写代码、不读客户端预计算值；定义修改产生新版本，历史版本和结果依据可追溯。

| 交付 | 行为 |
|---|---|
| 指标契约 | `MetricDefinition` 保存 `key/name/object_type/aggregation/field/unit/precision/dimensions/time_field/window_seconds/null_handling/version`。领域校验拒绝未知聚合、字段不存在、对非数值字段求和/平均、重复或非法维度、非法时间字段，以及只设时间字段或只设窗口；count 不需要字段且不接受空值按 0。 |
| 可复算引擎 | `domain/metric/engine.py` 对运行时对象快照计算 count/sum/avg/min/max；时间窗口按评估时刻向前滚动且含首尾，排除并分别统计窗口外、缺时间、非法时间对象；`skip` 丢弃空值，`zero` 将空值按 0 参与；维度按属性值分组，缺失维度归入 `null` 组；Decimal 四舍五入到声明精度。 |
| 不可变版本 | 创建为 v1；更新生成新版本（同 key、递增 version）；旧版本保持可读取和可评估；`expected_version` 不符返回并发冲突，验证失败不产生新版本。 |
| 权限与审计 | 查看/评估需 viewer，定义与更新需 editor；评估先经 `security.filter_objects` 再计算，创建/更新/评估写 `metric.create`、`metric.update`、`metric.evaluate` 审计。 |
| 管理入口 | 新导航「指标」页可新建指标、选择来源对象/数值属性、设置维度、时间窗口、空值规则、单位精度；可指定评估时刻、切换版本、查看主值、公式、统计计数和分组表。API 提供列表、详情、版本、创建、更新、评估；见 [页面](frontend/src/views/MetricsView.tsx) 与 [用例](src/onto_platform/application/metric_usecases.py)。 |

### 本轮证据

- 手工样例 [test_business_metrics.py](tests/test_business_metrics.py) 19 项：Order 五个对象（O1=10、O2=20、O3 空金额、O4 在窗口外、O5 缺时间）在 2026-01-01T10:10:00Z / 600 秒窗口下：总计 5、参与 3、窗口外 1、缺时间 1、空值 1、取值 2、求和 30；`avg skip=15.0` 与 `avg zero=10.0`、`min zero`/计数分组、版本保留与并发冲突、13 类非法定义、viewer/editor 边界、API 创建/列表/详情/评估/更新均覆盖。
- 无头 Chrome [metric_probe.py](tests/manual/metric_probe.py)：空表单保存被拒；在页面新建 `sum(Order.amount)`、按 `region` 分组、最近 600 秒、单位 CNY 的指标；指定评估时刻后显示 30 CNY、对象 5/参与 3/取值 2/空值 1/窗口外 1/缺时间 1 与 north/south 分组；编辑产生 v2（精度 1、空值按 0）并显示 30.0 CNY，切回 v1 仍可复算 30 CNY。Python 端口断言最新版为 v2 且历史共 2 个版本。
- [plan_probe.py](tests/manual/plan_probe.py) 在本轮改动后重新通过；旧指标/工作台/动作/查询浏览器回归不受导航新增影响。

本轮全量验证：后端 1366 项通过、4 项跳过（缺少 `mcp`、`rdflib`）；前端 15 个测试文件共 115 项通过；生产构建成功，主包仍超过 Vite 900 kB 警告阈值。

剩余差距：指标定义与评估接口已独立可用，但尚未接入 V03 智能视图的查询计划/组件数据下推，也未做 SQL/远程源下推；评估当前读取运行时对象快照并分组，大数据量性能与缓存策略未测（G04）。字段脱敏后的指标值语义和所有数据出口的权限一致性仍需 G01 专项核对。

## 12. 2026-12-24 实施记录（V01、V02）

本轮完成 V01、V02。业务问题先被解析成可核对的业务语义，再用同一份语义解析出的对象/实例重选焦点并规划视图。解析不调用模型，不从文本猜业务数据：词项必须来自本体、词汇表、运行时记录或已定义业务指标，无法确定时返回结构化澄清请求。

| 交付 | 行为 |
|---|---|
| 对象与实例 | 匹配对象名、显示名、词汇表术语，以及运行时记录的身份/名称字段；问题可把焦点从默认 Vehicle 切换到 TollStation，也可按车牌或名称锁定唯一实例。单字简称只在唯一对应对象时生效。 |
| 关系、时间、指标、过滤、比较 | 解析关系及其方向；`近七天`/`过去一周`/明确日期区间；数值属性或业务指标定义（含聚合方式和单位）；`余额低于 50` 这类过滤；`按车牌对比` 或恰好两个实例的对比请求。 |
| 澄清而非猜测 | 多个对象类型、实例或数值属性同时命中时，不编译错误目标，返回结构化 `clarification` 及候选列表；问题提到「收入」但没有对应字段时要求补充指标。API 在 `compiled:null` 的响应中同时给出 `error`，运行时显示可选候选。 |
| 焦点与计划联动 | 解析出的对象/实例真正驱动 `_select_focus`，bundle 的身份与关联对象随之改变；不同业务目标仍走既有规则规划，`trace` 与 `trend` 生成不同 program hash 与视角集合。 |
| 选取/裁剪理由 | `artifacts.intent.resolution` 列出问题解析、指标/过滤/时间、命中规则、最终视角、已裁剪视角与原因、未命中规则数及角色权限允许/裁剪的动作；编译链路抽屉可读，且已修复其缺失 `resolution` 导致无法打开的问题。capability 记录补上组件名和是否选中。 |

### 本轮证据

- [test_smart_ui_question.py](tests/test_smart_ui_question.py) 9 项：车牌实例 `鲁B67890` + `余额趋势` 真正成为焦点并解析 `sum(balance)`；`查看收费站` 切换目标对象；`近七天余额低于 50 的车辆` 解析时间、过滤且不把过滤字段误当指标；日期区间；`按车牌对比车辆余额`；`从车辆到收费站` 关系；`对比两辆车`；多个对象候选返回 `Vehicle / TollStation` 澄清；缺指标提示；业务指标定义优先；默认焦点显式标注；选取/裁剪理由和不同问题不同 program hash。
- 无头 Chrome [smart_ui_question_probe.py](tests/manual/smart_ui_question_probe.py)：在智能视图的业务提问框输入「查看收费站」看到 `对象 · TollStation` / `聚焦 · 济南西收费站`；输入「鲁B67890 的余额趋势」看到 `对象 · Vehicle` / `聚焦 · 鲁B67890`、`trend` 与 3 个视角；打开编译链路看到解析、指标、`最终视角：identity, statistics, state`、`裁剪：timeline · 本体不支持`、角色权限；输入「查看车辆和收费站」看到澄清候选；输入「车辆收入趋势」看到缺少指标字段提示。
- 既有 [test_smart_ui.py](tests/test_smart_ui.py)、[test_smart_ui_rules.py](tests/test_smart_ui_rules.py)、[test_smart_ui_studio.py](tests/test_smart_ui_studio.py) 共 58 项重新通过（与本轮 9 项合计 67 项）；原默认问题、规则包、LLM Studio 流程未受影响。

本轮全量验证：后端 1375 项通过、4 项跳过（缺少 `mcp`、`rdflib`）；前端本轮无改动（上一轮 15 个测试文件共 115 项通过，生产构建成功，主包仍超过 Vite 900 kB 警告阈值）。

剩余差距：本轮只完成「解析与规划理由」。时间范围、过滤、指标、分组、排序尚未真正应用到 `bundle` 数据查询（仍在 V03）；解析器是确定性的短语规则，不覆盖任意自由文本；澄清选项需要用户改写问题重新提交，没有多轮对话状态。

## 13. 2026-12-24 实施记录（V03）

本轮完成 V03。问题解析出的时间、过滤、分组、指标、排序与 limit 不再停留在解释字段：它们被写成 `statistics` 视角的合法 option，编译为 `DataTable` 查询并由同一次 bundle 真实计算。结果使用运行时 Order 对象核对，而不是客户端筛选。

| 交付 | 行为 |
|---|---|
| 查询条件解析 | 增加 `group_by`（按某属性、分区对比）、`sort`（按某字段从高到低/升序等）、`limit`（前 N 条）、`display=table`（表格/列表/明细）解析；时间短语绑定目标对象唯一时间属性，多个时间属性要求限定时段字段。 |
| 查询下推 | `artifacts.questionQuery` 记录应用到的选项：`chartType=table`、`filters`、`groupBy`、`metric.agg/field`、`sort`、`limit`；过滤/分组/指标经 `table.adjudicate_options` 本体校验后才进入 Blueprint。`statistics` 被编译为 `DataTable`，`bundle.viewPayloads.view_statistics.rows[0].table` 的行和总数来自真实对象。 |
| 时间与空值 | 有 `ordered_at` 的 Order 样例按 `2026-01-01` 日区间转换为 `gte 2026-01-01`、`lt 2026-01-02`；滚动时段使用 `-N s` 相对截止时间并已扩展 table helper 的秒单位。数值比较前显式丢弃 null/空字符串，避免空金额通过 `amount < 25`。 |
| 缺字段与理由 | 目标对象无时间属性时返回 `kind=time` 澄清，不再静默忽略时间范围；编译 trace 的 resolution 增加 `时间条件未应用` 或 `时间字段`，以及 `查询下推：statistics -> DataTable · ...`、选项裁剪理由。 |
| 展示选择 | 有过滤、分组、比较、排序、limit 或明确表格措辞时优先 `DataTable`；无查询条件但有「趋势」的问题仍保留 `StatisticChart`（不伪装成已下推表格）；既有关系/地图/画像规则选择不变。 |

### 本轮证据

- [test_smart_ui_question_query.py](tests/test_smart_ui_question_query.py) 6 项：金额低于 25 的表格只返回 O1/O2 两条（缺金额的 O3 不因空字符串误命中）；`2026-01-01 至 2026-01-01 金额大于 15 的订单，按 region 对比订单金额合计，按金额从高到低排序，前 1 条，用表格展示` 同时验证 `gt 15`、日期上下界、`groupBy region`、`sum(amount)`、`sort amount desc`、`limit 1`，实际结果为 `south / 30.00`，total=2；group comparison 默认按指标值降序；缺时间属性时澄清；趋势问题仍走 StatisticChart 且 `questionQuery` 为空；滚动窗口使用的 `-N s` 相对过滤单独验证。
- 无头 Chrome [smart_ui_query_probe.py](tests/manual/smart_ui_query_probe.py)：在业务提问框提交含时间、过滤、分组、指标、排序和 `前 1 条` 的完整问题，页面显示 DataTable `1/2 条`、列 `所属区域 / 金额合计`、唯一行 `south / 30.00`；打开编译链路核对下推详情（过滤值、group、sum、desc、limit）。旧 [smart_ui_question_probe.py](tests/manual/smart_ui_question_probe.py) 仍通过。
- 相关 SmartUI 套件（本文件 6 项 + 前轮 V01/V02 9 项 + 原 smart_ui、rule、studio、plugin、finance_lease、zero_etl）共 129 项通过。

当前全量验证：后端 1381 项通过、4 项跳过（缺少 `mcp`、`rdflib`）；前端本轮无改动（上一轮 15 个测试文件共 115 项通过，生产构建成功，主包仍超过 Vite 900 kB 警告阈值）。

剩余差距：下推目前完整作用于 `statistics -> DataTable`；趋势图、关系图、地图和画像仍使用既有焦点/关联 payload，不按这些查询条件统一裁剪；显式日期边界按日期字符串比较，跨时区时刻语义尚未专门验证；单条记录互相比对（非分组聚合）未转换为表格过滤；外部只读查询仍未消费 questionQuery。完整 E3 的三类样例仍需在具有对应时间/数值字段的业务工作空间上继续验收。

## 14. 2026-12-24 实施记录（V05）

本轮完成 V05。用已经不依赖车辆领域的金融租赁、产品和设备/站点样例重新核对智能视图适配层，确认对象标识、显示字段、文案、动作目标和空间组件都由当前本体与运行时数据决定；缺失能力不补造组件或假数据。

| 验证点 | 结果 |
|---|---|
| 非车辆对象标识与动作目标 | 融资租赁 `LeaseContract` 的焦点、身份字段 `contract_id`、属性标签和动作目标仍为租赁合同；真实执行 `risk_review` 返回 `LeaseContract/HT2025-003`。生成程序没有「车牌」「车辆」文案，也没有任何地图组件。 |
| 对象字段与文案 | 产品目录 `Product` 的画像标题（产品）、显示名和 `名称/价格/分类/stock` 字段来自产品本体；程序不含「车牌」「车辆」「通行」「收费站」。 |
| 空间组件 | 原 Device/Site 设备运维样例（非车辆）继续生成 `location`、`GeoMap`/空间变体和坐标点，并在浏览器内渲染；本轮的金融租赁/产品样例无经纬度，因此不生成 `location`/地图。 |
| 无时间字段 | 产品样例没有 `datetime` 属性，视角集合只有 identity、statistics、state、rule；不生成 `timeline`、`EventTimeline`、`GeoMap`、`ActionPanel`。 |
| 无动作 | 产品样例没有可执行能力：`permissions.allowed=[]`，程序无 `Mutation(`/`ActionPanel`。不会用样例动作或虚构目标填充。 |
| 空结果 | `价格低于 1 的产品，用表格展示` 通过真实下推得到 `DataTable`，`total=0`、`rows=[]`、列仍为产品字段；浏览器显示 `0/0 条` 和「没有可展示的记录」，没有残留匹配值或假行。 |
| 空工作空间 | 有已发布 Product 本体但无对象实例时 `smart_ui_meta.ready=false`，返回数据源/投影指导；直接编译被 `ValidationError` 拒绝，不编造对象。 |

### 本轮证据

- [test_smart_ui_nonvehicle.py](tests/test_smart_ui_nonvehicle.py) 4 项覆盖上述组合；重点不是新增功能，而是证明原有通用适配器没有被车辆字段或固定样例绑死。
- 无头 Chrome [smart_ui_nonvehicle_probe.py](tests/manual/smart_ui_nonvehicle_probe.py)：产品样例首次打开显示 `产品画像`、咖啡豆及名称/价格/分类，不出现车牌/通行费/收费站文字；输入 `价格低于 1 的产品，用表格展示` 后 DataTable 显示 `0/0 条` 与空态，正文不出现三个产品名。
- 空间/设备样例的正面路径由既有 [test_smart_ui.py](tests/test_smart_ui.py) 的 Device/Site 地理与空间变体测试覆盖，本轮回归通过。
- 相关 SmartUI 套件（本轮 4 项 + 前轮 9 + 6 项 + 原 smart_ui、rule、studio、plugin、finance_lease、zero_etl）共 133 项通过。

当前全量验证：后端 1385 项通过、4 项跳过（缺少 `mcp`、`rdflib`）；前端本轮无改动（上一轮 15 个测试文件共 115 项通过，生产构建成功，主包仍超过 Vite 900 kB 警告阈值）。

剩余差距：V05 只验证通用的非车辆与缺失能力路径，不替代真实业务领域的全部字段语义；设备样例有坐标和时间，金融租赁/产品样例没有，覆盖的是不同样例而非同一对象的全部组合。V04 的局部修改与 V06 的引擎切换/历史重编译仍未完成。

## 15. 2026-12-24 实施记录（V06）

本轮完成 V06，并修复了一个真实的外部引擎切换故障：把内置引擎复制到外部 checkout 后，`compiler/models/planner` 的 `....`/`..` 相对导入按 `onto_ui_engine` 顶层包加载会抛出 `attempted relative import beyond top-level package`，且加载器还要求一个内置目录原先不存在的 `onto_ui_engine.capabilities` 模块。结果 `ONTO_UI_ENGINE_SRC` 只在纸面上可用。现已改成平台绝对导入并补上兼容的 capabilities 导出，外部和内置路径都能导入。

| 验证点 | 结果 |
|---|---|
| 内置编译器独立启动 | `test_bundled_engine_without_external_checkout` 仍通过：无外部候选时编译成功，版本后缀为 `-bundled`，程序哈希稳定。 |
| 外部引擎切换 | 把内置 `engine` 复制成临时 `onto_ui_engine` 外部包、注入版本号 `9.9.9-external` 并通过 `ONTO_UI_ENGINE_SRC` 指向它；独立子进程编译成功，`bridge._engine()['source']` 指向外部根，`artifacts.engineVersion` 和程序结果来自外部版本。|
| 历史蓝图重编译 | 确定性生成的蓝图在运行时余额从 100 改到 137 后调用 `replay_generation`：`programHash` 和 blueprints 不变（不重新规划），但 bundle identity facts 的余额更新为 137、统计合计更新为 137.00。旧 program 不被信任为数据源；视图按当前运行时快照重编译。|
| 工具/载荷/授权一致 | owner 的 `查看车辆情况`：查询工具 `view_*` 与 `viewMap`、`viewPayloads` 一一有对应 payload，mutation 工具集合 == `permissions.allowed` == `{recharge}`，且程序中出现 `Mutation("recharge"`；viewer 无 mutation、allowed 为空。`toolClosure.closed=true`，`programTools` 与 `compiledTools` 集合等于 `toolsInProgram`。额外 payload 只是可选视图，不构成未声明工具。|
| 浏览器渲染/回放 | `plan_probe.py` 完整重跑通过（含 E1/E2/E4/E5、规则包/行业包、历史蓝图回放）；smart_ui question/query/nonvehicle 三份浏览器探针也重新通过，确认引擎切换未改变渲染。|

### 本轮证据

- [test_smart_ui_engine_contract.py](tests/test_smart_ui_engine_contract.py) 3 项：工具契约、外部引擎切换子进程、历史蓝图重编译。第二项在未修复前的错误为 `ImportError: attempted relative import beyond top-level package`，修复后版本号核验通过。
- 引擎修改：[compiler.py](src/onto_platform/application/smartui/engine/compiler.py)、[models.py](src/onto_platform/application/smartui/engine/models.py)、[planner.py](src/onto_platform/application/smartui/engine/planner.py)、新增 [capabilities.py](src/onto_platform/application/smartui/engine/capabilities.py)。
- 相关 SmartUI 套件（本轮 3 项 + 前轮 4/9/6 等 + 原 smart_ui、rule、studio、plugin、finance_lease、zero_etl）共 136 项通过。

当前全量验证：后端 1388 项通过、4 项跳过（缺少 `mcp`、`rdflib`）；前端本轮无改动（上一轮 15 个测试文件共 115 项通过，生产构建成功，主包仍超过 Vite 900 kB 警告阈值）。

剩余差距：外部引擎切换用内置引擎的本地副本验证了包加载/版本隔离，未连接真实独立 `vibe-可视化engine` checkout（当前机器不存在该目录）；历史重编译验证了数据更新下的重新取数和程序哈希稳定，未验证语法不兼容的旧蓝图迁移策略（不兼容时仍会按 L4 校验报错，这是既定行为）。V04 局部配置/差异/撤销仍待完成。

## 16. 2026-12-24 实施记录（F02）

本轮完成 F02。数据源页的「诊断」不再只是再点一次连通性测试：它一次读取声明的数据表，给出元数据、字段变化、质量与映射问题、连接结果、绑定状态和只读验证，并把结果保存在独立诊断快照中供下次比较。此前数据页只有 `测试连接` 与有限行预览，无法看到字段漂移或映射脱节。

| 交付 | 行为 |
|---|---|
| 诊断 API/用例 | `POST /api/workspaces/{wid}/datasources/{sid}/diagnose` 调用 `DiagnoseDataSource`（editor 权限）。返回 `connection`、`assets`（每列类型、非空/空值、样例、sample rows）、`field_changes`、`bindings`、`states`、`issues`、`read_only`。`bootstrap` 暴露 `platform.data.diagnose_source`。 |
| 元数据发现与字段变化 | 从真实源数据推断 string/integer/number/boolean 类型、非空/空值数与样例。每次诊断写入 `datasource_diagnostic` 快照（不是运行时对象）；第二次诊断对比上次列出新增、移除和类型变化，首次明确标记 baseline。 |
| 质量与绑定检查 | 对每个投影按当前源列检查 `id_field`/映射源字段是否缺失；按映射 filter 后统计映射行、缺主键、重复主键、字段空值。把最新 `projection_run` 的 succeeded/failed/skipped/never_run 与对象/关系写入数列出。只读查询 binding 若引用当前 source，也列为已绑定。 |
| 连接诊断与只读验证 | 使用既有 connector.test() 得到连接结果；失败返回 200 结构体（不是静默成功）。读取前后比较运行时对象类型计数并返回 `runtime_unchanged`/`before`/`after`；诊断过程不调用任何 `apply_delta`，也不把运行时报成被写入。 |
| 数据源页面 | 每个数据源行新增「诊断」抽屉：展示已配置/已绑定/执行成功状态、连接结果、只读前后对象数、每个数据表的列信息与样例、字段变化、投影绑定质量与问题、只读查询绑定。连接失败时显示错误，不显示只读通过或伪造的元数据。 |

### 本轮证据

- [test_data_diagnose.py](tests/test_data_diagnose.py) 5 项：标准交易库诊断（bound+executed_success、三 asset 类型、最近 run 写入数、bundle 质量）、二次诊断（新增 score、移除 plate、balance integer→string、缺失映射字段、重复主键 1）、未绑定静态源的失败状态、断开 SQLite 的 connection error、editor-only 与 HTTP 入口/sample_limit。
- 无头 Chrome [data_diagnose_probe.py](tests/manual/data_diagnose_probe.py)：点击数据源行「诊断」打开抽屉，核对连接正常、states 三标签、`VEHICLES 3 行 · 3 列`、字段漂移 `新增 score · 移除 plate · balance integer → string`、绑定错误与重复主键；断开源显示 `连接失败` 且不显示 `只读读取通过`。
- 既有 [test_data_edit.py](tests/test_data_edit.py) 13 项通过（与新增 5 项合计 18 项）；相关 SmartUI 套件和前端 115 项回归在上一轮基础上继续通过。

当前全量验证：后端 1393 项通过、4 项跳过（缺少 `mcp`、`rdflib`）；前端 15 个测试文件共 115 项通过；生产构建成功，主包仍有 Vite 900 kB 警告。

剩余差距：字段基线保存在本工作空间诊断文档中，只比较相邻两次诊断；空数据表没有列元数据，会以空列集合显示；只读验证以运行时对象类型计数前后一致为证据，未做字段级全量哈希；真实 MySQL/Trino/ES 元数据抓取仍取决于现有 connector，远程源超时只以既有 connector 错误呈现。

## 17. 2026-12-24 实施记录（O01）

本轮完成 O01。对象详情不再是 URL 之外的临时抽屉状态：打开详情、切换到关联对象、返回和刷新都由 `state?type=…&ref=…` 路由表达，入口统一。此前 `setOpenRef` 只改本地 state，刷新会丢详情、浏览器返回无法回到上一个对象，且从其他页面带 `ref` 进入时可能用默认对象类型查询。

| 交付 | 行为 |
|---|---|
| 详情路由 | [StateBrowser.tsx](frontend/src/views/StateBrowser.tsx) 打开对象时补 `type + ref` 到 hash；`params.ref` 变化同步抽屉状态（包括被清空）；直接带 `ref` 刷新会按 ref 的对象类型设置查询上下文。关闭详情会移除 ref 并保留 type。 |
| 返回与切换 | 浏览器后退会关闭详情或回到上一个详情；相关对象 chips 的 `onFollow` 在更新 trail 的同时写 URL，因此前后切换与回退保持一致。刷新、返回及切换对象均在真实浏览器验证。 |
| 入口统一 | [Workbench.tsx](frontend/src/views/Workbench.tsx) 对 `state.object.update` 等 action 中形如 `Vehicle/V001` 的 audit target 提供「对象详情」按钮，直接进入同一 state/ref 路由（原有点击仍定位审计记录，F01 不回归）。[SmartUI.tsx](frontend/src/views/SmartUI.tsx) 增加「打开焦点对象」：通过 `meta.focus` 的 identityKey/value 调用真实授权 `find` 找到对象后进入同一详情路由；不再只展示 iframe 而无法进入对象详情。搜索/筛选/ObjectTable 的打开也走同上 `openObject`。 |
| 上下文 | 路由同时带 `type` 与 `ref`；从详情打开相关类型时查询类型随 URL 改变。工作台对象链接包含目标类型，智能视图先从当前 focus identity 值查真实对象 id。 |

### 本轮证据

- 无头 Chrome [object_route_probe.py](tests/manual/object_route_probe.py)：从 `state?type=Vehicle` 打开 V001 → URL `ref=Vehicle/V001` → reload 仍显示该详情；浏览器 back 关闭；打开 V002 → 切关系 → 点击 `TollStation/ST001` → URL type=TollStation/ref 正确 → 浏览器 back 回到 `Vehicle/V002` 详情；关闭后 URL 无 ref；工作台真实 `state.object.update` 审计条目的「对象详情」进入 `Vehicle/V001` 路由；智能视图「打开焦点对象」也进入同一 `Vehicle/V001` 路由。
- 前端 [npm test](frontend) 15 文件 115 项通过；生产构建成功（保留 Vite >900 kB 警告）。既有 [workbench_probe.py](tests/manual/workbench_probe.py) 四项回归通过（改动 audit 行包装后审计定位仍可用）。
- 后端本轮无改动，上一轮全量 1393 项通过（4 skipped）保持不变。

剩余差距：「图谱」入口通过详情里的关系 chips / 智能视图同一焦点入口覆盖，没有做独立的全对象关系图页面；若需要从纯粹图节点直接跳详情，可在后续关系探索（O03）中接同一 `go("state", {type, ref})` 路由。对象详情暂不编码搜索过滤条件，返回列表时沿用当前类型（过滤行为仍由列表页内状态决定）。

## 18. 2026-12-24 实施记录（O02）

本轮完成 O02。对象详情的属性、规则、关系、变更、历史回读原本已有，但缺少一个把「这是什么对象、有哪些指标/动作、数据从哪来、最近谁改过」放在一起的阅读入口。新增「总览」页签并从现有授权接口读取真实数据，所有空分区都说明是没有定义、没有绑定、没有命中还是没有记录。

| 总览分区 | 数据来源与行为 |
|---|---|
| 基本信息与实时状态 | 引用、对象类型（描述/type）、实时属性数量、关系组数与引用数、规则命中数、变更事件数；超链接式切换仍用既有属性/规则/关系/相关记录/历史回读页签。 |
| 指标 | 读取 `GET /business-metrics`，只展示 `object_type` 等于当前对象的定义（名称、版本、聚合字段、维度、单位）。没有定义时明确说「还没有业务指标定义」并给「去定义指标」入口；该接口失败会显示部分数据读取失败原因。 |
| 业务动作 | 读取能力列表并按 `target_type` 过滤，展示名称、key、说明与权限语义；外部只读对象明确显示不能执行；无能力时显示「没有定义能力（动作）」。动作执行仍回到既有带真实对象上下文的动作选择。 |
| 数据来源 | 读取投影与数据源，列出覆盖当前对象类型的投影名、数据源、asset、主键字段及全部 `source_field→property` 映射；没有投影绑定时明确说明可能来自手工/外部/能力写入，而不是当作空数据源。 |
| 最近变更时间线 | 复用对象相关的 changes（seq/source/function/摘要）显示最近 5 条；没有变更明确说明。属性、规则等原有页签仍展示完整数据。 |
| 审计 | 读取最近 100 条 audit，筛选 target 精确等于引用或 detail 包含该引用的记录，显示时间/操作者/动作/详情摘要；没有则说明是最近 100 条内没有，而不是声称永远没有。 |

### 本轮证据

- 无头 Chrome [object_overview_probe.py](tests/manual/object_overview_probe.py)：创建 `车辆余额合计` 指标并真实更新 `Vehicle/V001.balance` 后，打开详情总览并核对对象引用/实时属性/关联对象、指标名称与 `sum(balance)`、车辆充值动作、主数据投影/交易库/vehicles/`balance→balance`、最近变更时间线和 `state.object.update` 审计；再打开无指标/无能力/无规则/无该项审计的 `TollStation/ST001`，核对每个空分区都有明确原因措辞。
- [object_route_probe.py](tests/manual/object_route_probe.py)（O01）、[action_feedback_probe.py](tests/manual/action_feedback_probe.py)（A04）在本轮改动后重新通过；`npm test` 15 文件 115 项通过，生产构建成功（Vite >900 kB 警告仍在）。
- 本轮只改前端和构建产物，上一轮后端全量 1393 项通过（4 skipped）保持不变。

剩余差距：总览的指标只展示当前对象类型的指标定义与口径，不内嵌逐指标实时评估（评估在「指标」页指定时刻计算）；审计只查最近 100 条（更久需要去设置-操作记录）；数据来源只展示投影绑定，外部只读查询的绑定路径不在此页呈现（对象详情仍显示 read_only 状态）；历史回读保持原 AsOfPanel 的可选快照交互。

## 19. 2026-12-24 实施记录（O03 / E2）

本轮完成 O03，并补齐 E2 的「返回后保留原对象、筛选与时间范围」。跨源按键批查与多跳执行原本已有：只读绑定从根查询按 `in`/`out` 双向展开，SQLite 与 static 源可以接在同一条路径上，显式路径最多 3 跳/8 条边，读取限制、游标及 `complete` 已存在。本轮补的是缺失目标透明化、重复源行容错和返回上下文。

| 改动 | 行为 |
|---|---|
| 缺失目标可见 | [semantic_query.py](src/onto_platform/application/semantic_query.py) 每个 `expand[]` 新增 `unresolved: string[]`（找不到下一跳的已授权来源 ref，排序去重）。缺目标不丢弃根对象、不抛错、不造对象；[ExternalPanel.tsx](frontend/src/views/ExternalPanel.tsx) 与 [Application.tsx](frontend/src/views/Application.tsx) 显示「部分展开目标未找到」及来源 ref，并明确未纳入结果。 |
| 重复边 | `Binding.unique_rows` 将同一主键的完全相同重复行折叠后再生成对象/边，重新 `in` 查询不会重复消耗 `max_related`；同主键但字段不同仍拒绝为 invalid/duplicate source identity。链接生成另做 `(from, type, id)` 去重保护。 |
| 深度/数量/循环 | 保留已有构造期约束：路径最长 3、展开边最多 8、`limit`/`max_related` 有硬上限，循环路径直接拒绝。既有 `test_limits` 与 `test_bound_multi_hop_query` 继续覆盖游标分页和循环拒绝。 |
| E2 返回上下文 | [StateBrowser.tsx](frontend/src/views/StateBrowser.tsx) 把列表筛选行与已应用 `query` 序列化到 `ctx` URL 参数，把关系浏览路径写入 `trail`；跨对象类型重挂载后恢复关系路径，浏览器后退恢复原对象/筛选/日期范围并重新执行同一查询。`ctx` 只保存筛选条件，不含任何读取结果或权限凭据。 |

### 本轮证据

- [tests/test_zero_etl_traversal.py](tests/test_zero_etl_traversal.py) 4 项：SQLite→static→static 两跳分布与步骤；把 P001 的入口门架改成缺失后仍返回 2 个根对象，`unresolved=["PassRecord/P001"]`、剩余 P006 的 Gantry→Section 路径仍展开且不泄漏缺失键；从 Gantry 以 `direction=in` 反查 PassRecord，三辆真实车对应 P001/P003/P006；重复 source rows 被折叠，边数仍为 2 且无重复键。
- 无头 Chrome [o03_probe.py](tests/manual/o03_probe.py)：route 查询缺 G-A1 后页面显示 1 个来源 `PassRecord/P001` 未找到下一跳，P006 → Gantry/G-A1 → Section/SEC-A 仍可展开查看 `rate_per_km`。
- 无头 Chrome [e2_context_probe.py](tests/manual/e2_context_probe.py)：给 Vehicle 增补 datetime 字段并真实更新后，在列表设置 `balance > 50` 与 `ts >= 2026-01-01` 两条筛选，只返回 V001；进入 V001，切到 TollStation/ST001 再浏览器后退，V001 详情及两条筛选值/比较方式均恢复、V002 仍未出现；再后退回到同一筛选列表。关系路径仍可点击返回 V001。
- [plan_probe.py](tests/manual/plan_probe.py) 完整重跑通过（E1 外部源刷新、两跳 route 页面/窄屏/空结果、E5、规则包/行业包回放）；`object_route_probe.py`、`object_overview_probe.py` 复跑通过。后端全量 **1397 passed, 4 skipped**（新增 4 项；mcp/rdflib 依赖缺失仍 skip）；前端 `npm test` **15 文件 115 项通过**；生产构建成功。

剩余差距：多跳目前仍是显式绑定审阅路径，不做自动路径发现/成本优化；跨源字段级血缘与合并仍属 R04；单页「外部只读」和「投影实例」仍是两个入口（共享对象详情路由）。E2 验证使用的高速样例通过 plate 参数从车辆进入通行记录，再经入口门架进入路段；没有新增 Vehicle→PassRecord 的显示关系边。

## 20. 2026-12-24 实施记录（R04）

本轮完成 R04。新增面向属性与业务指标的血缘接口和前端抽屉，血缘是组合已发布元数据，不复制原始属性值。

| 层面 | 行为 |
|---|---|
| [lineage_usecases.py](src/onto_platform/application/lineage_usecases.py) | `property_lineage` 校验运行时对象/属性，返回属性 schema、引用该属性的业务指标、所有覆盖它的投影映射（投影名、数据源、kind、asset、子键字段、mapping filter、最近 projection_run 状态/时间/操作者）、读取时间和条件。`metric_lineage` 复用 `MetricUseCases.get/evaluate` 的真实评估，附带指标值、版本、公式、行数/空值/窗口等样本计数、查询条件、维度/时间字段/窗口、字段映射以及 `computed_at`/`read_at`。 |
| 权限 | `_masked_fields` 复用当前 actor 的同一 PDP `object.read` 决策，读取其 `field_mask` 义务；返回值用 `masked` / `masked_fields` / 每字段的 `masked` 标记。血缘不返回原始属性值，只返回字段/映射元数据；当前字段被脱敏时指标评估走已有 `filter_objects` 的过滤/脱敏结果（例如剥离 balance 后 sum 为 0，而非原值）。PDP 判定异常时 fail-closed 返回 `*` 全字段脱敏。 |
| API | `GET /api/workspaces/{wid}/lineage/property?object_type=&property=` 与 `GET .../lineage/metric?key=&version=&at=`；metric 接口与评估同一版本/时刻复算，无读出时返回空 sources 和说明。`platform.lineage` 在 bootstrap 注册。 |
| [LineageDrawer.tsx](frontend/src/components/LineageDrawer.tsx) / [MetricsView.tsx](frontend/src/views/MetricsView.tsx) / [StateBrowser.tsx](frontend/src/views/StateBrowser.tsx) | 指标结果卡片显示「查看血缘」，打开时走真实 lineage API，展示数值、公式、条件、字段映射、源资产、最近同步、读取时间与脱敏提示。对象详情的每个属性旁提供「血缘」按钮，打开属性血缘并提供引用该属性的指标；两个入口均不需要手工复制 id。 |

### 本轮证据

- [tests/test_lineage.py](tests/test_lineage.py) 4 项：属性血缘返回投影/数据源/asset/id_field/balance 映射、成功 run 与引用指标，且 JSON 不含实际 plate 值；带 `dimensions=["plate"]` 的指标血缘同时显示 balance+plate 的字段映射、公式/条件/读取时间；发布真实 field mask 策略后 `bob` 的属性与指标血缘均 masked，指标值来自已过滤对象而非原值 120；HTTP 两条路由正确返回。
- 无头 Chrome [lineage_probe.py](tests/manual/lineage_probe.py)：在指标页评估 `车辆余额合计`（120 元）→「查看血缘」核对 `sum(Vehicle.balance)`、主数据投影/vehicles、交易库 static、字段映射、查询条件、读取时间；再到 `Vehicle/V001` 属性和「血缘」，核对属性→映射、数据集、引用指标及读取时间。两个抽屉真实加载 API，无页面错误。
- 前端 `npm test` 15 文件 115 项通过；生产构建成功（Vite >900 kB 警告仍在）。后端全量 **1401 passed, 4 skipped**（新增 4 项；mcp/rdflib 依赖缺失仍 skip）；既有 `metric_probe.py` 重新通过，确认评估/新版本 UI 未回归。

剩余差距：血缘覆盖投影 mapping 与业务指标，不覆盖只读 external read plan 的绑定表达式（外部来源页仍显示其自身执行计划）；只给字段/映射元数据，不给具体对象值采样；指标血缘按钮只在评估结果存在时展示（它追溯的是那一次评估的 value/read_at，而属性血缘随时可看）；字段脱敏标记来自当前策略，未存储历史策略版本。

## 21. 2026-12-24 实施记录（V04）

本轮完成 V04。此前 AI 生成台只有「继续修改」—调用模型再生成整个蓝图，没有只改一个组件、预览差异和撤销的确定性通道。本轮新增同步局部编辑，不改模型、不改对象/焦点/动作/其他视角。

| 层面 | 行为 |
|---|---|
| [studio.py](src/onto_platform/application/smartui/studio.py) | `local_edit_generation` 只接受 `perspective/title/options`；找到唯一视角后在 deepcopy 上修改，`options` 必须过当前 view plugin 的 `normalize_view_options` 白名单，剪除/非法即报错且不写版本；未变化的组件、context、actions、displayName 原样。成功后通过同一 `compile_smart_ui_blueprint` 重新编译，记录新 generation（`mode=local`，`parent_id`，`version+1`，programHash、engine/ontology 版本、plugin lock、trace/validation）。 |
| 差异预览 / 多轮 / 撤销 | `local_edit_generation(..., dry_run=True)` 返回 `_blueprint_diff(parent, candidate)` 而不持久化。`undo_generation` 取当前 parent 的蓝图生成新的 child（`mode=local`、instruction=`撤销到 vN`），不删旧版本；多次局部修改各成 parent 链，保留 lineage。 |
| API / 客户端 | 新增 `POST /api/workspaces/{wid}/smart-ui/generations/{gid}/local-edit`（body `{patch, dry_run}`）与 `.../{gid}/undo`；[api.ts](frontend/src/api.ts) 增加 `UiGenerationMode` 的 `local`、`SmartUiLocalEditPatch/Preview` 与 `smartUiLocalEdit/smartUiUndo`。 |
| [SmartUIStudio.tsx](frontend/src/views/SmartUIStudio.tsx) | 预览下方新增「单组件局部修改」：选择组件、组件标题、组件选项 JSON 白名单输入；「预览差异」调用 dry-run 并显示 before→after 差异但不创建版本；「应用局部修改」创建 child 并切到新版本；版本链/相对上一版卡片新增「撤销上一版修改」，并显示 local 模式标签与 option diff 标签。 |

### 本轮证据

- [tests/test_smart_ui_local_edit.py](tests/test_smart_ui_local_edit.py) 5 项：dry-run 不新增 generation；应用后只改 statistics view 的 title/options，其他 views、context、actions、displayName 完全相等且父版本未变；二次局部修改形成 v2/v3 lineage、undo 恢复 first 蓝图且仍是新版本；越界 option（limit=999）、修改 global actions、无变化 patch 均拒绝且不落版本；HTTP preview→local-edit→undo 契约通过。
- 无头 Chrome [v04_local_edit_probe.py](tests/manual/v04_local_edit_probe.py)：在生成台打开 deterministic 版本，选 statistics、标题「余额治理表」、table options → 预览差异显示 title/options 变更且 URL generation 仍是 parent → 应用后 URL 切到新 generation 且该组件值保持 → 点击「撤销上一版修改」再次生成 child、选组件列表不再出现「余额治理表」。
- 后端全量 **1406 passed, 4 skipped**（新增 5 项）；前端 `npm test` 15 文件 115 项通过；生产构建成功；`plan_probe.py` 浏览器回归重跑通过。

剩余差距：局部编辑支持 title 和 view plugin 白名单 options（当前 JSON 输入，未做逐字段下拉表单），不支持任意布局/颜色/脚本；撤销是整版恢复 parent 蓝图，不是撤销单个字段；没有基于 expected_version 的并发冲突提示（获取 version 后若已被删除/修改会按不存在/旧蓝图 rejected，尚无乐观锁）；生成台仍可通过模型 refine 修改全图。

## 22. 2026-12-24 实施记录（G06）

本轮完成 G06，并修复了资源限制的一个真实性缺陷。原有子进程沙箱已具备独立解释器、临时目录、环境变量白名单、墙钟超时、进程树清理、超时/源码/输出上限和调用审计；但 `_resource_limits()["enforced"]` 只检查了 `resource` 模块能否 import。macOS 上 `RLIMIT_AS` 的 `setrlimit` 会失败（当前虚拟地址已超上限），原实现一次 try 把异常吞掉，导致后面的 `RLIMIT_FSIZE`/`RLIMIT_NOFILE` 也没有设置。实测 64 MB 限制的插件分配 800 MB 仍返回成功，资源限制声明失真。

| 改动 | 行为 |
|---|---|
| 限制逐项安装 | [sandbox.py](src/onto_platform/application/smartui/sandbox.py) 对 `RLIMIT_CPU/AS/FSIZE/NOFILE` 分别 try/setrlimit；某一项失败不会再阻断后续限制。现在子进程实测可获得 `RLIMIT_FSIZE=65536`、`RLIMIT_NOFILE=64`。 |
| 父进程内存 watchdog | POSIX 父进程每 20 ms 用 `ps` 汇总子进程组 RSS；超过内存阈值立即 kill 进程组并返回 `ok=false`、`memoryExceeded=true`、`peakRssMb`、`memoryWatchdog=true` 的资源限制错误。`RLIMIT_AS` 在部分平台失败时仍有这层硬保护。 |
| 异常退出与输出 | `os._exit(7)` 等硬退出不再抛到调用方，返回 `ok=false/exitCode=7`；数 MB 插件 print 只保留 2 KB 诊断截断，结果行仍来自固定 wrapper，不会被插件 stdout 污染。超时失败审计写入 `timed_out/error/isolation/resource_limits`。 |

### 本轮证据

- [tests/test_p2_plugin_sandbox.py](tests/test_p2_plugin_sandbox.py) 新增 5 项、共 20 项通过：64 MB 下慢速循环分配内存的插件被 watchdog 杀死（`memoryExceeded`、`peakRssMb`），随后干净子进程仍能成功；`os._exit(7)` 返回失败且 host 继续运行；3 MB stdout 不污染结果且截断；POSIX 的子进程确实看到 FSIZE/NOFILE/CPU 限额；超时失败也写审计明细（`ok=false, timed_out=true`）。
- 后端全量 **1411 passed, 4 skipped**（新增 5 项；mcp/rdflib 缺失仍 skip）。本轮无前端改动，前端上一轮 115 项与构建保持。HTTP 沙箱路由继续由既有 `test_p2_advanced_api.py::test_plugin_sandbox_rest_returns_isolation` 覆盖。

剩余差距：隔离边界仍是同用户子进程：没有 chroot/文件系统 jail，网络明确为 `not-enforced`；没有独立降权 UID/容器/cgroup，父进程 RSS watchdog 是采样回收，可能短暂超限后再杀死（不是硬内存隔离）；Windows 无 watchdog/rlimit，只剩墙钟超时与进程树清理。插件运行仍是一次性 API 调用，不作为 `plugin host` 常驻插件注册。

## 23. 2026-12-24 实施记录（G05）

本轮完成 G05。外部只读查询此前 meta 虽写有 `consistency="independent_reads"`，步骤也有 `read_at`，但界面没有显式说明它不是事务快照，也没有把读取时间窗、来源和复核指纹组织起来。本轮让边界可读、可核对。

| 改动 | 行为 |
|---|---|
| [semantic_query.py](src/onto_platform/application/semantic_query.py) | 每次外部查询结果新增 `consistency_detail`：`mode=independent_reads`、`transactional_snapshot=false`、参与源（source_id/name/kind）、`read_count`、每步 `asset/path/operation/source/read_at/cache_hit`、`earliest_read_at`、`latest_read_at`、`read_span_ms`、`cached_reads`、`complete` 与 `snapshot_guidance`。步骤新增 `source_name`。`meta.result_digest` 对返回对象/展开结果做规范 JSON 的 sha256（不含 trace/随机值），重跑可比较；数据变更会改变指纹。 |
| [ConsistencyNotice.tsx](frontend/src/components/ConsistencyNotice.tsx) | 统一提示组件：「一致性边界 · 各源独立读取，不是事务快照」，显示源数量、读取次数、最早/最晚时间与跨度、逐步来源/资产/路径/read_at 表格、结果指纹；说明需要一致快照时先物化到运行时并按 `/state/history` 的 change seq 固定点回读，或重跑比较 `result_digest` 与各步 `read_at` 复核。 |
| [ExternalPanel.tsx](frontend/src/views/ExternalPanel.tsx) / [Application.tsx](frontend/src/views/Application.tsx) | 外部对象查询与应用的查询结果都显示一致性提示；[api.ts](frontend/src/api.ts) 补 `ConsistencyDetail`/`SourceReadTime` 类型。explain 时明确「尚未读取数据」，不声称有快照。 |
| 响应式修复 | 首次浏览器回归发现新提示在 390 px 下把页面撑到 523 px；增加 `consistency-notice` 的 min-width/overflow/wrapping 约束后窄屏恢复 390 px。 |

### 本轮证据

- [tests/test_external_consistency.py](tests/test_external_consistency.py) 3 项：SQLite passes + static 路网的 route 两跳查询显示 2 个源、3 次读取、最早/最晚/跨度、逐步 read_at 与 path，`transactional_snapshot=false` 且 guidance 指向 `/state/history`；同查询两次 result_digest 一致，改源数据后 digest 改变且复跑稳定；explain 的 read_count=0、时间窗为空且仍声明非事务快照。
- 无头 Chrome [g05_consistency_probe.py](tests/manual/g05_consistency_probe.py)：在 state 的外部只读 route 查询页面看到独立读取提示、3 行源读取时间表（passes/路网、gantries/sections、enters→has_gantry）、`不是跨源事务快照`、结果指纹与复核提示。
- 后端全量 **1414 passed, 4 skipped**（新增 3 项）；前端 `npm test` 15 文件 115 项通过；生产构建成功；`plan_probe.py` 完整浏览器回归重跑通过（含 390 px 窄屏断言）。

剩余差距：仍不提供跨源事务快照；`independent_reads` 是诚实声明而非可变的隔离级别。`result_digest` 只证明返回内容相同，不证明底层源未在两次读取之间短暂变化；guidance 指向既有运行时历史 seq 回读，但没有新增可在同一请求中锁定跨源读取的协议。单源 connector 自身是否支持事务快照也取决于具体 connector（当前静态/SQLite 读没有提供 snapshot 句柄）。

## 24. 2026-12-24 实施记录（G02）

本轮完成 G02。之前平台已有分散的查询步骤耗时、规则评估计数、执行记录和投影运行时间，但没有一个 read-only 的故障诊断入口，也没有把「哪一步源端读取超时」和具体审计事件关联。本轮新增聚合诊断服务和运行页诊断标签。

| 改动 | 行为 |
|---|---|
| [diagnostics.py](src/onto_platform/application/diagnostics.py) | `platform.diagnostics(wid, actor, window_seconds)` 只读聚合：查询次数/成功失败、平均/最大/P95 `duration_ms`、每次源端请求（应用、alias、source/asset、operation/path、rows、elapsed_ms、read_at、cache_hit、truncated）、失败明细与最近源端超时；规则评估次数/对象/规则/命中/耗时（仅新审计带 `duration_ms` 的样本计入 latency）；动作执行状态与 failed/refused/unknown 失败原因/耗时；每个投影的最近状态、最近成功时间、age_seconds、stale（>3600 秒）与原因。 |
| 超时定位 | [semantic_query.py](src/onto_platform/application/semantic_query.py) 每次 `query.external` 审计新增 `duration_ms`；Plan 记录 `last_step`，失败时写 `failure_step`（object_type/source_id/source_name/kind/asset/operation/path/limit）。规则评估审计新增 `duration_ms`；成功查询审计同时带 `consistency_detail`。诊断的 `drill.timeout` 直接来自带 `query_source_timeout` 的最近失败事件。 |
| 接口 / 页面 | `GET /api/workspaces/{wid}/diagnostics?window_seconds=`，`platform.diagnostics` 已接 bootstrap；[api.ts](frontend/src/api.ts) 增加诊断类型/方法。[Operations.tsx](frontend/src/views/Operations.tsx) 新增「故障诊断」标签：1/6/24 小时/7 天窗口、刷新、超时定位横幅（失败源、asset、路径）、查询与源端请求表、规则执行卡、动作失败表、数据新鲜度表。 |

### 本轮证据

- [tests/test_diagnostics.py](tests/test_diagnostics.py) 4 项：route 成功查询后显示 1 次查询、平均/最大耗时、3 个源端请求（passes→gantries→sections 与路径）；monkeypatch 真实 SQLite scan 超时后诊断 latest_timeout 指向 `PassRecord/passes` 的 `scan` 根读取步骤（error_code/retryable/duration/failure_step），成功源请求为 0；发布并评估低余额规则 + 调用不存在的 `Vehicle.nope` 后规则次数/对象/命中/耗时与动作 failed 记录/错误文本/耗时齐全，同时投影新鲜度 succeeded/age/reason 正确；HTTP `/diagnostics` 返回契约。
- 无头 Chrome [g02_diagnostics_probe.py](tests/manual/g02_diagnostics_probe.py)：标准工作空间诊断标签显示规则命中 2、动作失败 Vehicle.nope/FunctionNotFound、主数据投影/交易库新鲜度；零 ETL 工作空间注入一次 SQLite 超时后刷新，显示「最近一次查询超时 · 实时清分核对 / route」、`query_source_timeout`、失败步骤 PassRecord/passes/根查询，同时成功查询的 3 行源端请求带耗时与读取时间。
- 后端全量 **1418 passed, 4 skipped**（新增 4 项）；前端 `npm test` 15 文件 115 项通过；生产构建成功；`plan_probe.py` 浏览器回归重跑通过。

剩余差距：诊断是窗口内审计/记录的聚合视图，不持久化时序样本、不提供告警阈值或自动归因；查询延迟 P95 仅对带 duration 的成功审计计算，超时条目以 error_code 标注但有耗时；规则 duration 仅覆盖新增审计；动作失败仅取 execution 记录，不包含未进入执行的前置校验拒绝文字（那些仍在审计记录）；超过窗口的旧记录和超过 20/50 条列表限制的明细需缩短窗口/查看完整审计；本页不做自动超时演练按钮。

## 25. 2026-12-24 实施记录（G01）

本轮完成 G01 并修复了历史出口的权限绕过。复核发现对象读取已有行范围/字段脱敏，但 `/state/history`、`/state/as-of`、`/changes` 仍直接读内核原始值与变更日志，`/audit` 的 `state.object.update.properties` 与 `capability.invoke.changes` 也可能带出被脱敏字段的旧值/新值。已复现：`bob` 读 `Vehicle/V001` 时 `plate` 被掩码为 `鲁A***45`，历史/回放却返回原始 `鲁A12345`。

| 出口 | 修复后行为 |
|---|---|
| [history.py](src/onto_platform/application/history.py) `object_as_of` / `object_at_time` | 重建的快照仍由 `security.filter_objects` 执行同一行范围与字段 mask（含 `strip`）；不可见返回 `null`，不返回原始属性。前端 `AsOfPanel` 对 null 显示无权限提示；API 类型改为允许 `null`。 |
| `/state/history` 与 `/changes` | `changes_for` / `visible_changes` 对每个 change 应用同一安全策略：`create_object.properties`、`set_property.old/new` 按相应字段 mask 处理；被 strip 的字段省略并标 `masked=true`；`link/unlink` 任一端不可见即隐藏；未知 change kind 失败封闭丢弃。原 `/changes` 路由改走 `visible_changes`。 |
| `/audit` | [api.py](src/onto_platform/interfaces/api.py) 返回审计前调用 `history.redact_audit_entries`：`state.object.update.properties` 按目标对象策略脱敏；`capability.invoke.changes` 复用 change 脱敏。存储的审计记录本身不改，保留取证原貌。 |
| 既有出口核对 | 提示词观测已有 Agent masker 测试；读取缓存 actor/revision/过滤与再授权含 `test_zero_etl.py::test_cache_isolation_and_reauthorization`、`test_masked_expansion_is_blocked`；导出的字段/记录 mask 在 `test_security_distribution.py`；对象/关系/动作与跨源范围在 `test_security.py`、`test_zero_etl.py` 的权限测试随全量通过。 |

### 本轮证据

- [tests/test_history_security.py](tests/test_history_security.py) 4 项：字段 mask 下 `object_as_of`/`changes_for` 的旧值和新值均不含 `鲁A12345`/`鲁A99999`，显示 `*` 掩码；行范围只允许 `balance>50` 时 `V002` 的 as-of 为 `null`、其历史/全局 change 流被过滤，而 `V001` 仍可回读；HTTP `/state/as-of`、`/state/history`、`/changes` 不泄露秘密值且同样应用到 admin 的该 policy；HTTP `/audit` 对 `state.object.update` 的 plate mask、`capability.invoke` 的 balance diff strip 生效，底层 audit 仍保留完整原值。
- 后端全量 **1422 passed, 4 skipped**（新增 4 项 G01 测试；含 `test_security.py`、`test_security_integration.py`、`test_security_distribution.py`、`test_zero_etl.py` 等既有权限/缓存/导出测试）；前端 `npm test` 15 文件 115 项通过，生产构建成功；`plan_probe.py` 浏览器回归复跑通过。

剩余差距：审计脱敏覆盖了当前含业务数值的两类 detail（`state.object.update`、`capability.invoke`）；其它不直接嵌入对象属性值的审计 detail 保持原样。历史脱敏依赖当前 actor 的 policy 对其时刻快照的评估，不保存“当时策略版本”；删除后的对象历史会因无法按当前对象评估而失败封闭不可读。`/audit` 仍按 `security.read` 权限控制（默认 viewer），只对可读记录做投影脱敏。

## 26. 2026-12-24 实施记录（F03）

本轮补齐 F03 的两个缺口：可计算的派生属性与发布前可解释的影响/迁移预览。业务主键（identity）、生命周期（state_machine 及转换枚举校验）、单位、精度、枚举、最小/最大值、关系基数、temporal 模式（snapshot/history 与 `valid_from` lint）此前已存在并有表单/模型校验；本轮在 [ontology_f03 测试](tests/test_ontology_f03.py) 中把这些能力的配套新逻辑一起回归。

| 改动 | 行为 |
|---|---|
| [model.py](src/onto_platform/domain/ontology/model.py) / [validation.py](src/onto_platform/domain/ontology/validation.py) / [compiler.py](src/onto_platform/domain/ontology/compiler.py) | `PropertySpec.derived` 进入草稿 JSON 与编译 schema（为空不写，保持旧 schema 字节形状）。派生表达式在 validate 时做安全语法与属性引用检查；禁止作为 identity、状态机属性，以及 required/default/unique。 |
| [derived.py](src/onto_platform/domain/ontology/derived.py) | 纯 Python 表达式子集求值器：只读的属性引用、标量字面量、`+ - * / %`、比较、布尔、条件表达式、`abs/round/min/max/len`；禁止属性访问、下标、comprehension 与任意函数调用。 |
| 读取时求值 | `SecurityService.filter_objects` 在行范围与字段 mask 之后求值，派生值不落存储；公式输入被 mask/strip 时值缺失，matching mask 命中派生字段名时不重算，避免派生值绕过字段保护。 |
| [ontology_impact.py](src/onto_platform/application/ontology_impact.py) | 新增只读 `platform.ontologies.impact(wid, actor)`：比较草稿与上一 published 版本，给出对象/属性/关系增删改字段，`check_compatible` 的阻塞问题与逐项迁移步骤，validation errors，运行时违反新结构的样本数量；不改变生命周期/发布指针。 |
| API / 页面 | `GET /api/workspaces/{wid}/ontology/impact`。Ontology 页新增「发布影响」按钮和影响抽屉；点「发布」时先执行语义校验与 impact 预览：兼容才进入确认发布，不兼容则直接打开影响/迁移抽屉、不出现确认发布。`api.ts` 增加 `OntologyImpact` 类型与客户端方法。 |
| 设计器 | TypeDesigner 展开属性加入「派生表达式」输入；[modelDraft.ts](frontend/src/lib/modelDraft.ts) 阻止派生字段作为身份键/必填/默认/唯一。既有身份键、状态机、单位、精度、枚举、范围、时间模式等控件保留。 |

### 本轮证据

- [tests/test_ontology_f03.py](tests/test_ontology_f03.py) 5 项：草稿修订添加 `doubleBalance = balance * 2` 后通过 validate/publish，原始 gateway 对象没有派生值、`filter_objects` 读时为 200；字段 mask `balance` 后派生值消失；表达式验证拒绝未知属性/把派生字段当 identity/不安全调用；把 `balance.maximum` 降到 50 的修订，impact 返回 `maximum lowered`、迁移动作（高于新上限）、属性 diff、runtime violation，且草稿/部署保持在 v2 draft/v1 deployed；HTTP impact 路由可用。
- 无头 Chrome [f03_ontology_designer_probe.py](tests/manual/f03_ontology_designer_probe.py)：TypeDesigner 显示派生表达式输入且值为 `balance * 2`；平台兼容的追加派生属性显示「没有发现不兼容变更」「属性 +1」「Vehicle.doubleBalance」；点击发布遇到 `maximum lowered` 时显示「不兼容变更」「高于新上限」「Vehicle.balance」「allow_breaking」且没有确认发布按钮。
- 后端全量 **1427 passed, 4 skipped**（新增 5 项）；前端 `npm test` 15 文件 115 项通过；生产构建成功；`plan_probe.py` 浏览器回归通过。

剩余差距：派生表达式只支持安全子集，不是完整 SQL/Python 公式语言；派生值只在 `filter_objects` 读取投影中计算，不能用于内核过滤/排序/聚合（筛选按未存储的派生属性不会命中），也不写回存储；表达式只引用同对象非派生属性，故意禁止派生链。影响预览的运行时样本取自既有 `_state_violations` 前 5 条（显示为样本数，不是全量审计）；它给迁移步骤但不自动执行迁移，也无法在 UI 中提交 `allow_breaking` 覆盖运行时样本。`/ontology/impact` 仅 viewer 读取，发布权限仍由既有 editor 校验。

## 27. 2026-12-24 实施记录（Q03）

本轮完成 Q03。此前外部读取计划已支持过滤/limit/主键 keyset 翻页、步骤耗时和缓存/截断元数据；缺的是可选源端排序、聚合下推以及统一的计划/下推说明。

| 改动 | 行为 |
|---|---|
| [ports/query.py](src/onto_platform/ports/query.py) / [query.py](src/onto_platform/infrastructure/datasource/query.py) | `Scan` 新增 `order_by / descending / offset / group_by / aggregates`。SQLite/Static 的 SQL 支持 ORDER BY 方向、LIMIT OFFSET 和 `count/sum/avg/min/max` 与 GROUP BY；排序字段/聚合别名经 identifier 校验，参数仍绑定不拼值。 |
| 远程连接器 | MySQL/Trino 复用同一 SQL 生成（已验证生成的聚合 SQL、参数顺序、排序与 LIMIT）；Elasticsearch 支持 sort/from/size 并拒绝聚合下推；REST scan-v1 明确不支持 sort/aggregate 并拒绝。能力声明在 `reader.capabilities`，不支持的操作有明确指出连接器的 ValidationError。 |
| [semantic_query.py](src/onto_platform/application/semantic_query.py) | 读计划新增可选 `sort: {by, direction}` 与 root-only `aggregate: {group_by, metrics, offset}`（metrics op count/sum/avg/min/max）。聚合必须无关系展开、不能搭配 keyset cursor；非主键排序也不复用 keyset cursor。聚合在源端一次读取内完成，结果放在 `meta.aggregate.rows`，不物化 PassRecord。若 `object.read` 存在行范围或字段 mask，拒绝聚合下推并说明原因，避免聚合法绕过脱敏。 |
| 计划展示 | 每个步骤新增 `sort_direction`、`pushdown`（filter/sort/pagination/aggregate 的 location/direction/mode/reason）与 `group_by/metrics`；`meta.plan` 记录 mode、sort、聚合表达式与 pushdown。成功步骤保留来源、read_at、elapsed_ms、cache_hit、truncated；聚合步骤 cache_hit=false。`steps[].order_by` + sort_direction 反映实际排序。 |
| 前端 | [ExternalPanel.tsx](frontend/src/views/ExternalPanel.tsx) 在聚合结果时显示「源端聚合结果 · N 组」表格（分组列与指标列）并展示计划/下推摘要、降序方向和截断文字；[ReadBinding.tsx](frontend/src/views/ReadBinding.tsx) 提示高级 JSON 的 sort/aggregate 配置方式；[api.ts](frontend/src/api.ts) 扩展 QueryResult meta 类型。 |

### 本轮证据

- [tests/test_query_pushdown.py](tests/test_query_pushdown.py) 8 项：SQLite 根查询按 fee 降序、limit+1 截断/无 next_cursor，且步骤/plan/pushdown 可见；group_by plate 的 count/sum/avg 得到 5 组、总和 8 条与精确值（鲁A12345 2 条，91.5，45.75），不写运行时；offset 2/limit 2 的第二页与截断；REST 对 sort/aggregate 的明确拒绝原因；非法 group_by/metrics/op 在配置时拒绝；MySQL/Trino profile 捕获到 GROUP BY/SUM/COUNT/ORDER BY DESC/LIMIT 和正确参数；Elasticsearch 聚合被拒绝并说明。
- 无头 Chrome [q03_query_pushdown_probe.py](tests/manual/q03_query_pushdown_probe.py)：外部查询选择 `pass_stats` 后显示「源端聚合结果 · 5 组」、PLATE/ROW_COUNT/TOTAL_FEE/AVG_FEE 及 91.5/45.75，展开计划看到 `计划 aggregate`、聚合表达式与 `filter/sort/pagination/aggregate=source`；切换 `sorted_passes` 显示 `按 fee 降序`、上限 3、已截断和 aggregate=none 的原因。
- 后端全量 **1435 passed, 4 skipped**；前端 `npm test` 15 文件 115 项通过，生产构建成功；`plan_probe.py` 浏览器回归通过。

剩余差距：排序/聚合只作用于 root（聚合禁止 relation expand，子展开仍按源主键升序）；普通对象读取的非 `$id` 排序没有 offset 入口且 `next_cursor=None`，只能作为单页排序结果；聚合 offset 上限 100000 且没有缓存；Elasticsearch 只能下推过滤/排序/offset，不支持聚合；REST 只声明过滤下推。MySQL/Trino 聚合通过 profile/驱动 mock 验证 SQL，不是 G03 所需的真实连通性验收。聚合下推会对行范围/字段 mask 明确拒绝，不会在平台做回退聚合。

## 28. 2026-12-24 实施记录（Q01）

本轮完成 Q01 的跨路径身份合并。此前运行时对象与外部虚拟对象分别可查，但缺少同形协议把两条路径放进同一结果集；本轮新增只读 `POST /api/workspaces/{wid}/objects/query` / `platform.unified_objects`。

| 改动 | 行为 |
|---|---|
| [unified_objects.py](src/onto_platform/application/unified_objects.py) | 接收 `object_type`、`filters`、`paths`（`runtime` 或 `virtual{app_id,alias,params}`）、`limit/offset`。读取物化对象时走运行时 gateway + `security.filter_objects`，虚拟对象走既有 `RunAppQuery`（已授权/已脱敏）。按已发布 ontology 的 identity 字段（缺失则 `$id`；identity 字段被字段 mask 时回退 `$id`，防止掩码值碰撞误合并）生成业务主键并合并。 |
| 选择与冲突 | 同一业务主键只出现一次；以调用方 `paths` 顺序为首选优先级，记录每条路径的 kind/label/object_id、选择 path_id/path_order/reason，以及差异字段和冲突对象的完整 read-only 快照。冲突不丢、不双计。`read_paths` 记录各路径 returned/read_at/revision/trace_id。 |
| 统一协议 | 过滤器使用 `prop__op`（$id 可用，支持 eq/ne/gt/gte/lt/lte/in/contains），在合并后施加以保证两条路径同一语义；按 business_key 稳定排序后输出 `total/returned/limit/offset/has_more/next_offset`，并给出 `raw_returned`、`duplicate_groups`、`merged_duplicates`、`conflict_count`。 |
| 接口与页面 | [api.py](src/onto_platform/interfaces/api.py) 增加只读 POST 路由；[semantic_query.py](src/onto_platform/application/semantic_query.py) catalog 的 plan 增加 object_type 供 UI 定位统一读取；[ExternalPanel.tsx](frontend/src/views/ExternalPanel.tsx) 查询结果下新增「按业务主键合并运行时」按钮和统一读取表（原始→去重、身份字段、读取路径、选择依据、冲突字段）；[api.ts](frontend/src/api.ts) 增加 `UnifiedObjectResult` 类型与客户端方法。 |

### 本轮证据

- [tests/test_unified_objects.py](tests/test_unified_objects.py) 5 项：声明 identity `code` 时 runtime 2 条 + virtual 2 条 → `raw_returned=4`/`total=2`/`duplicate_groups=2`/`merged_duplicates=2`，记录选中 runtime 以及 `preferred_path_same_identity`，虚拟单路径仍保留业务主键；统一过滤 `balance__gt`、offset 分页与非法过滤拒绝；外部同键不同值产生 `conflicts`/`preferred_path_with_conflict` 但总数仍 2；无 identity 的旧工作世界回退 `$id`；HTTP objects/query 返回分页结果。
- 无头 Chrome [q01_unified_objects_probe.py](tests/manual/q01_unified_objects_probe.py)：在外部查询结果点击「按业务主键合并运行时」，显示「统一读取 · 原始 4 → 去重 2」、身份字段 code、重复组 2、已合并 2、冲突 0、运行时→虚拟路径、两行业务键 C001/C002、`runtime + virtual` 和 `preferred_path_same_identity`。
- 后端全量 **1440 passed, 4 skipped**；前端 `npm test` 15 文件 115 项通过，生产构建成功；`plan_probe.py` 浏览器回归通过。

剩余差距：统一读取先把所选路径的返回集全部载入内存后合并/过滤/分页（没有向各路径下推统一过滤或分页）；显式 `paths` 才能组合，默认只读 runtime，虚拟路径的请求参数由调用方逐条提供；同一主键值不同会保留冲突和候选对象，不自动裁定业务真值；业务主键取已发布 ontology 的 identity，`$id` 回退与 mask 回退会在响应中明示但不是业务身份。合并结果不写回运行时、不进入缓存；`limit/offset` 只在合并后集合上生效。

## 29. 2026-12-24 实施记录（R03）

本轮完成 R03。此前对象详情能展示已发布规则的实际评估，但没有规则的依赖图/推导顺序，也没有可解释的推荐动作；本轮把规则之间的关系、同时命中冲突和建议动作补齐为只读分析，不让规则写事实。

| 改动 | 行为 |
|---|---|
| [domain/rule/model.py](src/onto_platform/domain/rule/model.py) | `RuleSpec` 新增可选 `depends_on` 与 `conflicts_with`（规则 id 列表）；空列表不写入序列化，旧规则行 key set 不变。 |
| [domain/rule/graph.py](src/onto_platform/domain/rule/graph.py) | 稳定的 Kahn 拓扑排序（就绪节点按 priority/name/id）；报告依赖环、缺失引用、显式冲突对；`validate_rule_links` 在创建/更新时阻止自引用、未知引用、依赖环。 |
| 规则写入/评估 | CreateRule/UpdateRule 接收 `depends_on`/`conflicts_with` 并校验；API `POST /rules` 传入。EvaluateRules 返回 `rule_order`（拓扑序）与 `conflicts`（同一对象上双方都命中时的冲突对/对象/名称）。新增 `GET /rules/graph`、`POST /rules/recommend`。 |
| 推荐动作 | `RecommendRuleActions` 仅在规则确有命中时返回候选：能力必须是已发布且 target_type 等于对象类型；当前 actor 需通过 `editor` 调用权限；用 `CapabilityVerifier.check_preconditions` 检查对象当前属性与前提。合格项进入 `recommended_actions`，权限不足/前提不满足进入 `blocked_actions` 且带 reason；无命中的对象不推荐。 |
| 证据页面 | `/state/evidence` 增加 `rule_order`、`rule_graph`、当前命中规则的 `conflicts` 与 `recommendations`；[evidence.py](src/onto_platform/application/smartui/evidence.py) 的规则证据带 `dependsOn`/`conflictsWith`。 [StateBrowser.tsx](frontend/src/views/StateBrowser.tsx) 的「业务规则」页显示推导顺序、冲突横幅、推荐动作与不可执行原因；[api.ts](frontend/src/api.ts) 扩展类型。 |

### 本轮证据

- [tests/test_rule_dependency_advice.py](tests/test_rule_dependency_advice.py) 4 项：依赖图拓扑序/缺失引用/冲突对，且把 A 改为依赖 B 被拒（cycle）；V002 低余额使 A/B/C 同时命中，返回 `rule_order` 与一对 `conflicts`，V001 无冲突；admin 可推荐 `Vehicle.recharge` 与满足 `balance < 50` 前提的 `Vehicle.low_review`，`balance >= 1000` 的 `Vehicle.vip_review` 在 blocked 中且 reason=precondition_not_met，V001 不推荐，bob(viewer) 得到 permission_required；HTTP `/rules/graph` 与 `/state/evidence` 均返回拓扑序、冲突与推荐。
- 无头 Chrome [r03_rule_dependency_probe.py](tests/manual/r03_rule_dependency_probe.py)：Vehicle/V002 的「业务规则」页显示「推导顺序：A 低余额 · v2 → C 极低余额 · v2 → B 低余额复核 · v2」、冲突横幅、车辆充值/低余额复核推荐、VIP 复核执行前提不满足。
- 后端全量 **1444 passed, 4 skipped**；前端 `npm test` 15 文件 115 项通过，生产构建成功；`plan_probe.py` 浏览器回归通过。

剩余差距：`depends_on` 当前决定展示/返回的推导顺序，不把前序规则结果写入条件求值上下文（纯声明规则仍独立判定）；`conflicts_with` 是显式声明的冲突对，不会自动从任意条件语义推导冲突；`conflicts` 只覆盖当页评估对象；推荐动作只按对象类型、`contract.preconditions` 与 editor 角色过滤，不检查能力参数是否已填/风险审批/额度，不自动执行；推荐不是持久化建议，规则包 manager 的 JSON 编辑器未提供专用 depends/conflicts 表单（API 字段可用，按规则/证据页仍可读）。

## 30. 2026-12-24 实施记录（F07）

本轮完成 F07。此前 `/ask` 已返回命中的本体概念/对象/关联证据，`/agent` 已有步骤时间线；缺口是不能显式引用当前对象和已保存对象集合、工具调用/失败没有结构化状态，以及无模型时只给技术报错。

| 改动 | 行为 |
|---|---|
| [intelligence_usecases.py](src/onto_platform/application/intelligence_usecases.py) | `RunAgent.__call__` 新增可选 `context: {refs: ["Type/Id"], sets: [{app_id,alias,params}]}`。引用对象经 gateway + 当前 actor 的 `filter_objects` 脱敏后读入上下文；引用集合通过既有 named query 在当前权限下重查（runtime 集合回退为 agent=False，但 external read-plan 的 allow_agent 门不被绕过）。上下文含来源清单（ref 状态/对象、set 返回条数/参数键/错误）并有大小与上限（20 refs / 10 sets，文本截断）；缺失对象/集合错误作为引用状态记录。 |
| 上下文注入 | `AgentRunner.run` 接受可选 `context_text`，作为数据区（不是指令）附加在首轮用户消息之后；同一 Agent 得到当前对象/集合的已授权内容，不需要模型猜测。`run_dict` 新增 `context` 与 `tool_calls`。 |
| 工具调用/失败 | `tool_calls` 每步记录 tool、args、`ok` 与 `error`；unknown tool 观察改为 `tool error: ...`；前端 Timeline 对失败标红并显示「工具调用失败」原因；成功/失败的 tool chips 显示「成功/失败」。原有 TimeLine 仍显示 thought/args/完整 observation，作为证据来源。 |
| 前端入口 | StateBrowser 对象抽屉新增「问 AI 关于此对象」→ `assistant?ref=Vehicle/V002`；ObjectSets 的每个已保存集合新增「问 AI」→ `assistant?set=<app>|<alias>`。Assistant GoalRunner 可编辑「引用当前对象」「引用对象集合」并展示「本次引用」的状态/条数。API `/agent` 接受可选 context。 |
| 模型不可用 | 无 provider 时仍抛 ValidationError，但明确说明：可在设置配置模型；不用模型仍可用「问一问」确定性语义检索或规则包的确定性模板生成规则。 |

### 本轮证据

- [tests/test_assistant_context.py](tests/test_assistant_context.py) 4 项：脚本模型首轮消息含 `REFERENCED OBJECT Vehicle/V002` 与 `REFERENCED SET ... (1 objects)`，context 摘要为 refs/set 状态且工具调用 `get` 成功；未知工具使 `tool_calls[0].ok=false`、error 含 unknown tool 且 observation 以 tool error 开头；不存在对象标 `not_found` 并写入提示上下文；无模型错误含 deterministic rule-pack templates 与「问一问」。
- 无头 Chrome [f07_assistant_context_probe.py](tests/manual/f07_assistant_context_probe.py)：从 Vehicle/V002 抽屉点「问 AI 关于此对象」后引用字段预填，选择 `set_low_balance` 集合，页面显示本次引用/1 条；脚本模型的 unknown tool 步骤显示失败原因，get/finish 显示成功。
- 后端全量 **1448 passed, 4 skipped**；前端 `npm test` 15 文件 115 项通过，生产构建成功；`plan_probe.py` 浏览器回归通过。

剩余差距：上下文是请求内快照，不构成可复现的会话记忆；引用对象/集合只在发起时读取一次，模型执行能力后的变化不会自动刷新上下文；上下文文本每个对象截断 4000 字符、集合取前 20 条，过长内容可能截断；tool_calls 的 `ok` 只按观察是否以 tool error 开头判定，不重新验证观察里的业务输出；没有模型时不提供自动规则生成入口，只告知「问一问/规则包模板」两条确定性路径。

## 31. 2026-12-24 实施记录（G04）

本轮把过去「没有性能/容量数据」的空白补成本地可复现实测与书面策略。

| 内容 | 结果 |
|---|---|
| 大对象集合 | 内存运行时批量写 5000 条 Vehicle（耗时 2913.86 ms）；gateway.find_objects + security.filter_objects 连续 5 次平均 26.58 ms、p95 31.09 ms。 |
| 多跳查询 | 临时 SQLite 的 passes 增加 1000 行，root limit=100；3 步 passes→gantries→sections，展开 101 条；3 次冷读平均 3.50 ms、p95 4.14 ms。 |
| 缓存 | 同一查询 cache_seconds=30：冷 3.00 ms → 热 2.60 ms，热读 3/3 步 `cache_hit=true`。小数据墙钟收益有限，主要确认缓存命中路径；策略仍默认 cache=0，重复只读请求可设 30–300 秒。 |
| 并发 | 8 个 worker 并发 16 次 cache=0 的同一多跳查询，16/16 成功；平均 44.30 ms、p95 57.02 ms。 |
| 资源 | 单次多跳 tracemalloc 峰值 358,131 bytes；测试进程 rusage maxrss 72089600 bytes（包含整个测试世界）。 |
| 物化一致性 | seed Vehicle 的 Projection 运行时读与同源外部查询的 type/id/properties 规范化后完全一致，各 2 条；外部结果 digest `sha256:0639bcff77…`。 |

**策略结论**：宽扫描/重复读且容忍陈旧时优先物化运行时；窄过滤/新鲜读走源端 `ReadPlans`；重复只读外部查询才开启 30–300 秒内缓存并保持现有 actor/绑定版本/筛选隔离与重鉴权；自动物化按「重复次数 × 单次外部延迟 > 回填成本 + 陈旧容忍」判断，按实测 5000 条回填约 2914 ms、单次约 3.5 ms 仅是约 800+ 次重复的粗门槛，不自动创建 Projection 或后台调度。完整测量方法与边界在 [g04-performance.md](docs/analysis/g04-performance.md)，原始数字在 [g04-performance-measurement.json](docs/analysis/g04-performance-measurement.json)；脚本为 [g04_performance_probe.py](tests/manual/g04_performance_probe.py)。

剩余差距：实测是单机内存/临时 SQLite 实验室数据，不是并发 SLA、真实远程源或持续压测；没有验证进程重启后的磁盘缓存、分布式并发或网络延迟；`自动物化`目前是经实测得出的门槛策略，仍由调用者/运维显式执行 Projection，不含后台自动触发；真实远程连接器的独立验证仍属 G03。

## 32. 2026-12-24 实施记录（G03）

本轮建立 G03 的逐连接器、逐维度验收矩阵，并按“未连接的环境保留待验状态”如实报告。当前会话没有真实 MySQL、Trino、Elasticsearch 或外部 REST 服务，故**不作 28 项已通过的错误结论**。

| 内容 | 文件 |
|---|---|
| 验收矩阵 | [connector_acceptance.py](src/onto_platform/application/connector_acceptance.py) 固定 4 种 kind × 7 个维度（driver/auth/tls/field_mapping/pagination/timeout/limits）；读 `ONTO_QUERY_PROFILES` 与 `ONTO_G03_REST_BASE_URL` 只判“是否配置”和驱动模块是否存在，不把配置存在当验证成功。 |
| 自动报告 | [g03_connector_acceptance.py](tests/manual/g03_connector_acceptance.py) 输出/写 JSON；包含 `pending_count=28`、`live_checks_run=false`、所有 check 非 `verified`、本地合同测试引用、后续 live 验收步骤。 |
| 安全 | 报告不含 profile 名/host/password/headers；测试用带 secret 与 host 的 env 断言序列化无泄露。 |
| 本地证据 | MySQL/Trino/Elasticsearch 的 mock profile 绑定、SQL/ES 下推和超时映射，REST 的 scan-v1 合同/不支持操作显式拒绝进矩阵说明；明确标注为 mock，不等于真实认证/TLS/索引/限额验证。 |

### 本轮证据

- [tests/test_connector_acceptance.py](tests/test_connector_acceptance.py) **2 项通过**：无环境时 4 类连接器、7 维 28 项全 pending 且 connected=false；注入含 `host` 与 `password` 的 profile 后仍不泄露且不会自动升级为 verified。
- [g03_connector_acceptance.py](tests/manual/g03_connector_acceptance.py) 实跑生成 [g03-connector-acceptance-measurement.json](docs/analysis/g03-connector-acceptance-measurement.json)：pymysql/trino 未安装，ES/REST 标准库 HTTP 驱动可用，`ONTO_QUERY_PROFILES` 为空；28/28 pending。说明见 [g03-connector-acceptance.md](docs/analysis/g03-connector-acceptance.md)。
- 目标环境的 live 验收仍需真实服务：配置只读凭据后确认 `live_environment.connected=true`，逐项验证驱动/认证/TLS/字段映射/分页/超时/限额，再改为 verified。本轮没有凭空填 verified。

剩余差距：真实连接器验收仍 pending（环境缺失，非代码失败）；自动报告只显示状态，不执行真实 connection/search 或证书/限额校验；Elasticsearch/REST 复用 urllib 的驱动存在性不能证明 TLS 或认证配置有效；后续部署环境需按矩阵重新运行并逐项签收。

## 33. 2026-12-24 实施记录（F06）

本轮完成 F06，形成 36/36 checklist。应用在原有“视图 / 查询 / 智能体 / 挂载能力”的定义上新增可编排页面；页面没有绕过已有权限与脱敏边界。

| 改动 | 行为 |
|---|---|
| [model.py](src/onto_platform/domain/application/model.py) | `Application` 新增 `pages`（旧行默认 []）与 `lineage_id`（旧行回退 id）；`to_dict/from_dict` 保留。`ApplicationSpec` 同步 pages。 |
| [application_pages.py](src/onto_platform/application/application_pages.py) | 页面含 `id/title/description/parameters/components/links`。参数支持 string/number/integer/boolean/date、默认值、必填；组件 `kind=view` 引用已有视图，`filters` 支持 `{"$param":"name"}` 绑定；校验缺失视图/属性/参数、重复 id、链接目标与参数。组件 limit 1–500、最多 20 个组件/链接。 |
| 运行时预览 | `PreviewApplicationPage` 按当前 actor 走 gateway + `security.filter_objects`；view 绑定 query_alias 时走 RunAppQuery 而不能再加 filters。草稿预览要求 editor，已发布预览要求 viewer。参数错误/必填缺失被拒绝；预览返回每组件 objects/total/truncated/meta、links 携带值和 as_actor。 |
| [application_usecases.py](src/onto_platform/application/application_usecases.py) | PublishApplication 校验 pages（当前已发布本体）；发布追加 `application_version` 快照，版本号按 lineage 递增；CloneApplication 继承 lineage_id 与 pages。PublishApplication 不能直接重发已发布应用。 |
| 版本回退 | `ListApplicationVersions` 返回同一 lineage 的版本摘要；`RollbackApplicationVersion` 先按当前已发布本体/能力复验快照，再创建一个共享 lineage 的回滚**新草稿**（不改旧发布、不重写历史）；再次发布产生更高版本。 |
| 前端 | [ApplicationPages.tsx](frontend/src/views/ApplicationPages.tsx) 增加「页面 N」与「版本」页签：页面参数表单、预览、按组件显示 ObjectTable、跨页链接携带参数、草稿页面 JSON 编辑保存；版本列表与「回滚到版本 N 为新草稿」。发布应用仍走原 PublishApp，发布后页面只预览不可改。 [api.ts](frontend/src/api.ts) 增加 pages/preview/versions/rollback 类型与客户端。 |
| API | `POST .../applications/{aid}/pages`、`POST .../pages/{pid}/preview`、`GET .../applications/{aid}/versions`、`POST .../applications/{aid}/rollback`。 |

### 本轮证据

- [tests/test_application_pages.py](tests/test_application_pages.py) **5 项通过**：默认参数把低余额过滤为 V002，参数改为 200 后返回 V001/V002，links 将 station_status=congested 带到收费站页并过滤为 ST001；缺视图/未定义参数/未知属性/未知目标页拒绝；草稿 viewer 被拒、发布后 viewer 可预览；发布后字段掩码策略让 bob 预览 plate 变为 *** 且 outsider 被拒；发布 v1 → clone 改参数发布 v2 → 回滚为共享 lineage 的 draft（旧发布仍服务 v2，draft 恢复 v1 默认值）→ 再发布得 v3，版本按 [3,2,1]；HTTP pages/preview/publish/versions 路由通过。
- 无头 Chrome [f06_pages_probe.py](tests/manual/f06_pages_probe.py)：`?tab=pages` 下默认参数预览只显示 Vehicle/V002，改为 200 后出现 V001；点 `查看拥堵收费站 · stations` 后跨页预览只剩 TollStation/ST001 且参数 status=congested；版本页显示 2 视图/0 查询/2 页面，点「回滚到版本 1 为新草稿」跳转到名称含「回滚草稿」的草稿，版本页仍共享 lineage 并可见 v1。
- 后端全量 **1455 passed, 4 skipped**；前端 **15 文件 115 项通过**；生产构建成功；`plan_probe.py` 浏览器回归通过；`git diff --check` 通过。

剩余差距：页面编排目前是 JSON 编辑（没有拖拽画布或逐字段页面表单）；页面组件只支持既有 `view`，不直接编排任意 React 组件；query-bound view 不支持再叠页面 filters；链接只能从源页参数复制并立即预览，不能写回目标控件；预览每次完整读取最多 500 条并按 limit 截断，没有跨页 cursor/服务端分页；`lineage_id` 以旧行 id 回退，所以历史发布前的老数据不会自动补回 lineage；回滚是生成新草稿再发布，不是直接切换已发布指针；用户身份验收基于当前启用策略，策略变化后的既有页面没有额外缓存。

## 34. 2026-12-24 增量实施记录（MCP v1 + AI 交互 skill）

此节是 36 项 checklist 之外的后续目标，不改变 36/36 的原有完成度。

| 实现 | 结果 |
|---|---|
| [mcp.py](src/onto_platform/interfaces/mcp.py) | 连接绑定 workspace + actor（必须显式或 env，无隐式 admin）；默认只读，`--enable-write` 才注册 `capability_invoke`/`agent_run`；24 个只读工具（含 5 个 legacy alias）覆盖发现、统一对象查询、关系/历史、规则/证据/诊断/血缘、应用查询/页面、指标、能力合同。`objects_query`/legacy find 走 `UnifiedObjectQuery`；get/related 逐对象执行 `security.filter_objects`；写工具要求 `idempotency_key`，用平台 `execution_id` 与状态。 |
| 统一协议 | 所有工具返回 `CallToolResult.structuredContent={ok,data,evidence,page,warnings,error}`；失败 `isError=true`，错误码来自 `errors.classify`；写结果 `status=unknown` → `execution_unknown`，不自动重试。 |
| Resources / Prompts | `onto://workspace`、`/ontology`、`/ontology/{object_type}`、`/applications`、`/capabilities`；`investigate_object`、`suggest_actions`、`compare_metric`、`explain_failure`（只提议方法，不授权写入）。 |
| Skill | [SKILL.md](skills/onto-platform/SKILL.md) 与 3 个 reference 更新为已实现工具名、参数、错误码与使用边界；明确读前发现、无证据不结论、写前确认+幂等+复验。 |
| 依赖 | `mcp>=1.0,<2`（2.x 更改 FastMCP API/skip 契约）；dev extra 也包含 mcp。`tests/test_mcp.py` 不再因缺包跳过。 |

### 验证

- `tests/test_mcp.py` **12 项通过**：默认只读与写工具隐藏、schema 无 actor/workspace_id、bob/viewer 字段掩码及 legacy alias 安全、viewer 写被拒且状态不变、能力合同/幂等重放、规则证据/推荐、诊断/血缘、应用查询/页面、指标、Resources/Prompts、无模型指导、配置模型运行、真实官方 MCP SDK stdio 握手（initialize → list_tools 24 → platform_describe）。
- `tests/test_mcp_skill_contract.py` **2 项通过**：skill frontmatter/相对链接合法、所有已实现工具名均被引用、不再有旧 `execution_record_id`/未加固文案。
- 全量：后端 **1469 passed, 3 skipped**（均为缺 `rdflib` 的跳过项）；前端 115 passed；`pip check` 无依赖冲突；`git diff --check` 通过。

剩余差距：Streamable HTTP 传输与多 workspace 显式切换不在 v1；未对真实远程源做 MCP 超时/取消演练（只用平台错误分类与测试桩）；skill 以仓库目录交付，未安装到某个 DSH profile 的 skills 发现路径。

## 35. 2026-12-25 增量实施记录（MCP 管理面补全）

针对上一轮“不能操作全部功能”的缺口，MCP 增加公开 use-case 的管理调度层，
同时保留角色、确认、幂等和审计边界：

| 能力 | 实现 |
|---|---|
| `platform_schema(domain?)`（只读，始终可用） | 动态列出当前 24 个管理域、77 个 read-classified / 136 个 write-classified action；指定域返回 action 的参数名、必填和默认值。 |
| `platform_read(domain, action, payload?)`（只读，始终可用） | 仅允许 read-classified action；对 organization 的 tree/list/get 和 async_tasks.list 补上 HTTP 层的 `security.read` 守卫。 |
| `platform_manage(domain, action, payload?, confirm=false, idempotency_key="")`（仅 `--enable-write`） | 通过 `inspect.signature` 严格匹配参数，连接注入 workspace/actor（payload 中传这些字段会 validation 失败）；未知域/action/参数拒绝；写操作无 `confirm=true` 返回 `confirmation_required`，无 key 返回 `idempotency_key_required`；成功后写 `mcp_operation` 收据，同 actor+domain+action+key 同 payload 重放旧结果（`evidence.idempotent_replay=true`），同 key 改 payload 拒绝。内部/危险路径排除：capabilities.invoke、applications.run_agent、eval bind、async restore/scheduler、webhook/event bridge transport helpers、security.list_groups、org clock/id_factory/principal 等。所有 action 最终走原 use case 的角色和业务校验。 |
| 覆盖 | 24 域：workspaces、ontologies、data、capabilities、applications、rules、business_metrics、business_events、releases、state、objectives、workflow、standards、eval_sets、digital_twin、security、organization、llm_config、exports、webhooks、event_schemas、event_bridges、async_tasks、plugin_sandbox。涵盖创建/更新/发布/校验/删除/版本/回滚/策略/发布/查询等前一轮列出的管理缺口。 |
| Skill / 文档 | 新增 [admin-operations.md](skills/onto-platform/references/admin-operations.md)：schema 发现、逐域 action 表、确认-幂等-重放流程与守卫；[SKILL.md](skills/onto-platform/SKILL.md) 增加管理面路径；[mcp-tool-contract.md](skills/onto-platform/references/mcp-tool-contract.md) 与 [mcp-platform-design.md](docs/mcp-platform-design.md) 第 12 节同步更新；README 更新工具描述。 |

### 验证

- `tests/test_mcp_admin.py` **6 项通过**：schema 域/action/参数发现；`platform_read` 只读和 organization 守卫；24 域代表 read 调度；confirm/key/replay/冲突；viewer 经 manager 仍被 usecase 拒绝；actor 不在第二位的 `capabilities.delete` 成功调度且可重放。
- `tests/test_mcp.py` **12 项通过**（含真实的 MCP stdio client 握手）；`tests/test_mcp_skill_contract.py` **2 项通过**（含新工具和相对链接）。
- 全量：后端 **1475 passed, 3 skipped**（仅缺 `rdflib`）；前端 115 passed；`pip check` 无冲突；`git diff --check` 通过。

剩余差距：未暴露 identity_directory、SCIM、MFA、break-glass、tenant 管理与低层 dispatcher/verifier/controller/事件日志内部（它们保留各自认证/控制台/HTTP 路径）；`platform_manage` 是域白名单 use-case 调度器，不是任意 HTTP/Python 执行；read/write 分类按 action 名保守推断，少数读语义（rules.evaluate、metric.evaluate、data.test_source 等）走 write 分类，专用只读工具仍可无确认使用；未做 Streamable HTTP/多 workspace 切换；skill 仍以仓库目录形式交付，未安装到 DSH profile。

## 36. 2026-12-25 缺陷修复（智能视图工具面板空白）

症状：智能视图的侧栏「业务视图」「动作审计」点击后整页空白。二者都打开同一个 `tools`
inspector；渲染器逐行执行 `tool.roles.join(" / ")`，但 `compile_smart_ui` /
`compile_smart_ui_blueprint` 的 `compiled.tools[]` 只有 name/kind/description/
inputSchema，没有 `roles`。渲染期 `TypeError` 使 React 整棵子树卸载，表现为空白。

修复：在 `bridge._decorate_compiled_tool_roles()` 给每个 tool 补齐 `roles`：
mutation 取 `permissions.decisions[actionId].roles`，query 取
`permissions.callerRoles`；在 `compile_smart_ui` 和 AI Studio 重新编译
`compile_smart_ui_blueprint` 两条出口统一调用，并保留外部引擎兼容。
`tests/test_smart_ui_engine_contract.py` 对 deterministic、viewer 与
generation_view 的 tools 角色字段加回归断言。全量 1475 passed, 3 skipped；
前端 115 passed；`git diff --check` 通过。

## 37. 2026-12-25 演示示例数据真实化

修复示例数据“字段形态不符合语义”的问题，覆盖四条用户路径：

- `examples/highway_settlement/demo.py`：号牌改为合法中国车牌（如 `鲁C7N216`，
  去掉带间隔点的 `鲁C·00001`），运营单位用工商全称，地区统一到省/市；
  `ts` 由字符串改为 `datetime`，时间改为带秒的离散样本；金额/里程/费率补充
  `unit`/`minimum`，分类和状态补充 `enum`，同时补充 `Vehicle.plate` 字段与
  对应映射。保持 244.5 元账实一致与全部对象计数不变。顺带修复运行结束因
  局部 `objects` 变量未返回导致的 `NameError`，README 同步更新。
- `examples/toll/data/build_db.py` 与 `examples/traffic/demo.py`：替换顺序号
  式假号牌为合法、多样号牌；toll 样例的 84 行/138 边/计数保持。
- 数据页「插入样例」：改为符合字段特征的静态数据，号牌合法、站点有真实
  名称/行政区划代码/省/状态，车辆带车型与所有人类型。
- 本体工程流样例模板：`_sample_template()` 不再把所有 string 写成“示例”、
  number 写成 0。按 property `enum`/描述/类型生成两行字段相关的值（车牌、
  电话、邮箱、日期时间、金额、状态等）；根据 identity 生成引用，自动生成
  本体关系样例；生成结果可直接经 `add_sample` 校验通过。
- 新增 `tests/test_highway_demo_data.py`（2 项：形态约束 + 内存全链路运行），
  [test_workflow.py](tests/test_workflow.py) 新增样例模板回归；
  `tests/test_query_pushdown.py` 更新号牌断言。全量 **1478 passed, 3 skipped**；
  前端 115 passed + `tsc --noEmit` + `npm run build` 通过。

## 38. 2026-12-25 前端易用性迭代 Round 1

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。修复：工作空间名白字白底、智能视图统计卡缺 `.stat-row` 布局、工作台“项待办”与业务待办混淆、SLO/目标英文空样本 reason、AI 视图未开始显示排队中、AI 助手车辆占位不随本体、能力函数名断词、按钮 accessible name、对象集合标签歧义、选中对象提示低对比度、aside 地标与 segmented hint 对比度。桌面 axe 13/13 页面清零，390px 无页面级横向溢出；前端 115 tests + tsc + build，后端新增 SLO 中文 reason 回归断言。

## 39. 2026-12-25 前端易用性迭代 Round 2

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。修复：权限数据范围 AST 的人读条件摘要；Drawer accessible name + 进入焦点 + Tab 陷阱 + Esc + 恢复焦点；确认框默认聚焦取消并支持 Esc/Tab 循环；390px 属性名不再断词；健康 controller 周期不再写审计/outbox（从失败恢复或无提议时保留），新增 controller 静默周期测试。

## 40. 2026-12-25 前端易用性迭代 Round 3

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。为审计/事件列表 API 增加 exclude_actions/exclude_types（先过滤再 limit，memory+SQLite+EventLog），UI 默认隐藏 controller 日常周期并给出可逆勾选；工作台/对象总览/能力确认/操作记录/事件页/近期事件统一改用。metrics.events_unrouted 排除 controller.converged 心跳（8917→16）。新增 tests/test_audit_noise_filter.py 4 项，全量 1484 passed, 3 skipped；axe 14 个页面/关键 Tab clean。

## 41. 2026-12-25 前端易用性迭代 Round 4

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。指标空态/表单占位符改为从当前本体生成（去掉 Order.amount/order_amount/订单金额）；AI 抽屉与应用智能体目标去掉不存在的车辆余额例子；copy.audit 加禁用词。命令面板增加 Tab 焦点陷阱与关闭后焦点恢复，.cmdk-group 对比度修到 muted token。前端 115 tests/build/tsc 通过；15 个页面/关键 Tab 的 axe 复核 clean，打开态命令面板 axe clean。

## 42. 2026-12-25 前端易用性迭代 Round 5

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。390px 移动端 axe 发现 `operations`、`security` 的横向滚动表格无法键盘聚焦（scrollable-region-focusable）；为 Operations/Security/SecurityPeople/ApplicationPages 共 16 个手写 `.tablewrap.auto` 补 tabIndex={0}。移动端 15/15 页面 axe clean，实测焦点进入表格后 ArrowRight 使 scrollLeft 0→40；前端 115 tests/build 通过。

## 43. 2026-12-25 前端易用性迭代 Round 6

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。新增 lib/auditLabels.ts 把常见审计动作/事件目录转为中文短标签（未知码原码回退），接入工作台最近活动/事件流、设置操作记录、对象审计、能力执行审计、运行事件页；原始码在 title/次要行保留。新增 2 项标签单测，前端 117 passed；桌面+390px 各 15 页面 axe clean，移动端无横向溢出。

## 44. 2026-12-25 前端易用性迭代 Round 7

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。补扫二级 Tab（移动 40 / 桌面 31）后发现：Settings 系统自检 h1→h3 跳级改 h2；SecurityPeople/Security 5 处空操作列表头改「操作」；AI视图生成记录副标题 .studio-row-sub 从 --faint 改 --muted 修对比度。所有二级视图 axe clean；前端 117 tests/build 通过。

## 45. 2026-12-25 前端易用性迭代 Round 8

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。SPA 增加按当前页面/工作空间更新 document.title；导航/工作空间切换时 scrollTo(0,0)，但保留审计 focus 定位例外。验证 320px 顶层及二级 Tab 无横向溢出；1440/390 顶层 15/15 axe clean；前端 117 tests/build 通过。

## 46. 2026-12-25 前端易用性迭代 Round 9

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。ErrorNote/Field error 与若干原始错误条补 role=alert；公共 Btn busy 增加 aria-busy。空指标保存验证 role=alert 出现并保持抽屉；节流请求验证处理中 aria-busy/disabled 与完成清除。1440/390 顶层各 15/15 axe clean，前端 117 tests/build 通过。

## 47. 2026-12-25 前端易用性迭代 Round 10

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。移动端关闭态侧栏 visibility:hidden 移出 Tab 顺序；nav-burger 加 aria-expanded/aria-controls；打开导航时记录 opener、聚焦当前导航项并 Tab 循环，关闭恢复 opener。实测屏外 13 个按钮消失、焦点循环与 Esc 恢复正确。768 顶层截图巡检无溢出；1440/390 各 15/15 axe clean，前端 117 tests/build 通过。

## 48. 2026-12-25 前端易用性迭代 Round 11

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。全局 keydown 为 role=tablist 增加 ArrowLeft/ArrowRight 循环、Home/End 并激活目标 Tab；设置分区与本体对象详情实测通过。前端 117 tests/build 通过。

## 49. 2026-12-25 前端易用性迭代 Round 12

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。AIView/StateBrowser 无名 tablist 补 aria-label。修对象详情卡 Loading：ObjectDrawer 改用 state/history 精准查，changes_for 在 redaction 前按 ref 过滤；visible_changes/API changes 支持并默认 limit=200。修复前 history 15s 超时，修复后 0.26s、详情 2.3s 打开；tests/test_history* 14 通过，全量 1486 passed,3 skipped；前端 117 tests/build。

## 50. 2026-12-25 前端易用性迭代 Round 13

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。StateBrowser 变更流水抽出 ChangeItems：默认显示前12项+展开其余N项/收起，summary 改中性“共N条记录”，修正新增按钮间无分隔的文本粘连。默认 Tab 焦点从51降为12+1；展开前后 axe clean；前端 117 tests/build 通过。

## 51. 2026-12-25 前端易用性迭代 Round 14

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。能力模板从固定 balance/passes 改为按目标对象本体动态生成（数值字段/实际关系/只读 fallback）；修复新建能力参数删除按钮 aria-label 与可见「移除」不一致的 label-content-name-mismatch。打开态 axe 桌面/390 clean；前端 117 tests/build 通过。

## 52. 2026-12-25 前端易用性迭代 Round 15

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。新增 contractExampleFor，能力表单的契约示例按当前目标对象的真实字段生成（Section.length_km 数值增量、Operator.name unchanged、未选对象空骨架）；CONTRACT_EXAMPLE 保留兼容。前端 118 tests/build 通过。

## 53. 2026-12-25 前端易用性迭代 Round 16

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。清理剩余硬编码 balance 示例：应用查询动态占位、FilterRowEditor 默认属性名、派生表达式 amount、身份异步任务真实能力/对象、页面过滤 amount__lt；copy.audit 增加禁用词。前端 118 tests/build 通过。

## 54. 2026-12-25 前端易用性迭代 Round 17

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。修复工作台本体术语把 VocabTerm 对象 String(v) 成 [object Object] 的问题，改渲染 v.concept；copy.audit 加回归断言；扫描全站无 object Object。前端 119 tests/build 通过。

## 55. 2026-12-25 前端易用性迭代 Round 18

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。Workbench 使用驱动三张统计卡的 foot 由 intelligence.ask/intelligence.agent/capability.invoke 改为 auditActionLabel 中文标签。前端 119 tests/build 通过。

## 56. 2026-12-25 前端易用性迭代 Round 19

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。历史 redaction pass 内加 visibility（ref+属性快照）与当前对象缓存，修 Round12 遗留的初始 change stream 5s 延迟；端点 5.35s→1.72-1.83s，history 0.26→0.16s，UI 0.82s ready。history* 14 passed，全量 1486 passed,3 skipped。

## 57. 2026-12-25 前端易用性迭代 Round 20

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。ListProjections 从 projection_run 聚合补 last_check_at/last_change_at；Data 页“最近检查/最近变更”不再恒为未返回，空态改尚未检查/尚无变更。新增断言；全量 1487 passed,3 skipped；前端 119 tests/build。

## 58. 2026-12-25 前端易用性迭代 Round 21

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。DataQuality 支持 indicators 回退，Workbench/Operations 传入 metrics.indicators，投递异常显示未路由16/死信0而非未返回；新增 2 项组件测试，前端 121 passed。

## 59. 2026-12-25 前端易用性迭代 Round 22

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。Security 仅 active tab 输出存在的 aria-controls 并移除重复局部箭头处理；全局 Tab 键盘逻辑支持焦点在 tablist 容器时从 selected tab 导航。前端 121 tests/build 通过。

## 60. 2026-12-25 前端易用性迭代 Round 23

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。新增 lib/modal.ts topModal/isTopModal；Drawer/Confirm/CommandPalette 的 Esc+Tab 仅 topmost 响应，App Esc 不再关闭底层 AI 抽屉并只在无 modal 时关移动导航，CmdK 在 modal 打开时不叠开 palette。嵌套确认框 Tab/两阶段 Esc 实测修复。

## 61. 2026-12-25 前端易用性迭代 Round 24

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。Field 用 useId 为直接输入控件生成/复用 id，label htmlFor 真正关联，保留 aria-label；新增 2 项 Field 组件测试，前端 123 passed/18 文件；点击 label 聚焦 input，axe 顶层仍 clean。

## 62. 2026-12-25 前端易用性迭代 Round 25

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。Field hint/error 生成 id 并由直接输入控件 aria-describedby 引用，error 时加 aria-invalid；保留原有描述引用。新增 Field 第3测试，前端 124 passed/18 files。

## 63. 2026-12-25 前端易用性迭代 Round 26

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。公共 Drawer 增加通用 dirty 快照/input+change/drawer-body button 变化检测；dirty 时 Esc/遮罩/X 弹 ConfirmDialog 放弃确认，未改直关，保存成功不受影响。实测指标表单完整路径；前端 124 tests/build。

## 64. 2026-12-25 前端易用性迭代 Round 27

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。临时空工作空间审查：新增 emptyWorkspace helper 并在 Workbench 过滤预期空态错误（不再误报部分概览失败），SmartUI/AIView 空本体不再标接口不可用，Capability 旧充值示例改通用文案；copy.audit 加旧词。空态审查对象已删除；前端 126 passed/19 files。

## 65. 2026-12-25 前端易用性迭代 Round 28

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。ErrorNote 增加 tone warn/retryLabel；SmartUI/AIView/Metrics 对空本体用 amber role=status + 去创建本体 CTA，真实错误仍 alert/重试。临时空空间实测 CTA 跳 ontology；已删除。新增 2 测试，前端 128 passed/20 files。

## 66. 2026-12-25 前端易用性迭代 Round 29

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。直接 axe standalone /smart-ui/ 发现 60 对比度 + 4 region 失败：新增 accessibility.css 重设 muted/muted-2/clay AA 色并用 index 加载，观察脚本给 .question-bar aria-label 业务提问。1440/390 axe clean；新增 static a11y 测试；全量后端 1489 passed/3 skipped；前端 128 passed。

## 67. 2026-12-25 前端易用性迭代 Round 30

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。standalone SmartUI inspector：aside→div role=dialog aria-modal、关闭图标 aria-label、JS URL bump；新增 accessibility.js focus→close、Tab trap、Esc close + trigger focus restore，bundle 回退时 role=region。drawer 开/关 axe clean，Tab/Esc/focus 实测；静态断言+全量 1490 passed/3 skipped。下一轮：identity popover button-name/region。

## 68. 2026-12-25 前端易用性迭代 Round 31

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。SmartUI identity popover：div role=dialog aria-modal aria-label、close aria-label；accessibility.js 抽通用 overlay guard 支持两个 dialog（preferred focus、Tab trap、Esc、focus restore、role-chip aria-controls/haspopup），bundle v3 / a11y.js v2。popover axe clean、10 Tab 留内、Esc 恢复 role-chip；inspector 无回归；全量 1491 passed/3 skipped。

## 69. 2026-12-25 前端易用性迭代 Round 32

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。axe 不检 placeholder::placeholder；实际 studio.css --faint #758993 低对比。styles.css faint→#706a60，studio.css faint→#5b707a；computed placeholder rgb(91,112,122) 白底。新增 CSS token AA 测试（两层/全背景），前端 21 files/129 passed；Settings axe clean。

## 70. 2026-12-25 前端易用性迭代 Round 33

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。App 路由变化后从侧栏/nav-burger/旧内容/body 发起时 focus 新页 #main-content h1（避开 topbar 控件/modal/audit focus），命令面板切页也聚焦 h1；SideNav 增加 onNavigate 关移动菜单，修当前页点击菜单不关。前端 129 tests/build。

## 71. 2026-12-25 前端易用性迭代 Round 34

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。ToastStack 外层固定 role=status 改为按 toast kind：err alert、其余 status，aria-atomic；export ToastStack 并新增测试。实测 Settings 空名提交 toast.err role=alert。前端 130 passed/22 files。

## 72. 2026-12-25 前端易用性迭代 Round 35

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。CommandPalette 输入框 combobox+expanded+autocomplete+controls+activedescendant；listbox id、option id，分组 role=group/aria-label 且视觉标题 aria-hidden。ArrowDown 指向并选中 opt1，空查询移除 activedescendant；axe clean。前端 130 tests/build。

## 73. 2026-12-25 前端易用性迭代 Round 36

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。SmartUI AI 生成台数据范围 listbox：6 个 option 均 Tab 可达→ roving tabindex 仅1个0，支持 ↑↓/Home/End，搜索输入↑进入首个 option；无结果 fallback。前端 130 tests/build。

## 74. 2026-12-25 前端易用性迭代 Round 37

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。Shell 全局 MutationObserver 给所有 tablist 做 roving tabindex：仅 selected/可用 tab tabIndex0，其余 -1；跟随 click/Arrow/抽屉内 tab 更新。多页扫描各 list 恰好 1 个 zero；Settings ArrowRight 转移。前端 130 tests/build。

## 75. 2026-12-25 前端易用性迭代 Round 38

记录见 [frontend-usability-iteration.md](docs/frontend-usability-iteration.md)。回归扫描 1440/390 axe 15 页 clean；320 Workbench 溢出18px（audit-row button nowrap）→ .audit-row white-space normal，再扫15页全部 scrollWidth<=320。前端130 tests/build。
