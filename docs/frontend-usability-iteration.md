# 前端易用性与界面合理性迭代记录

> 目标：从易用性与界面合理性出发，自动分析并多轮修复可见的不合理问题。
> 每轮以真实服务（`http://127.0.0.1:8100`）+ headless Chrome 的 1440×913 桌面视图和
> 390×844 移动视图为基线，配合 `axe-core` 4.14 自动化检查和页面文本扫描。

## Round 1 — 2026-12-25

### 范围与证据

- 逐页检查工作台、本体、数据、能力、应用、对象实例、指标、智能视图、AI 视图、
  运行、AI 助手、设置、权限 13 个一级页面。
- 逐 Tab 检查本体（4）、应用（9）、AI 视图（2）、运行（5）、设置（5）、权限（7）
  共 32 个子视图。
- 桌面 axe 基线：13/13 页面都有 `color-contrast` 严重问题（`.ws-chip > b` 为
  白字白底），部分页面有 `label-content-name-mismatch` 与重复 `aside` 地标。
- 390px 视图：13/13 页面 `scrollWidth == innerWidth`（无页面级横向溢出）；仍需
  处理窄屏表格的局部可读性。

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U1 | 左下角当前工作空间名 `高速清分结算` 几乎不可见（继承按钮白字，背景 surface 白色） | `.side-foot .ws-chip` 显式 `color: var(--ink)` |
| U2 | 智能视图 4 个统计卡各占整行，首屏被 4 张大卡撑满 | 补 `.stat-row` 四列 grid，960px→2 列、620px→1 列；统计卡同 y 同行 |
| U3 | 工作台“下一步”计数写“1 项待办”，与上方“业务待办 / 无待办”矛盾 | 改为“1 项建议” |
| U4 | SLO/目标空窗口出现英文 `no samples in the evaluation window` | 后端 SLO/目标 reason 全面中文化（“评估窗口内没有样本/样本不足/存在越线指标”等） |
| U5 | 尚未生成任何 AI 视图时，“生成过程”已显示“排队中” | 无 generation 时显示灰色“未开始” |
| U6 | AI 助手占位仍是 `Vehicle/V002`、余额不足车辆，与当前 Operator 领域不符 | 首对象类型动态生成提问/目标/引用占位 |
| U7 | 能力清单函数标识 `Settlement.settle` 在窄列断成 `settle` 两半 | `.capability-key` 不拆词 |
| U8 | axe 报告复制/编辑按钮 accessible name 不含可见文案 | aria-label 改为“克隆为草稿：…”、“编辑信息：…” |
| U9 | 对象实例页 `对象集合 · 0` 容易被读成查询结果为 0 | 改为“已保存的对象集合 · 0”，与查询结果区分 |
| U10 | 对象选择器/模型树选中行的小号英文提示对比度不足 | 选中态 hint 使用选中前景色/继承色 |
| U11 | 生成页多个无标签 aside，屏幕阅读器地标重复 | 主导航、生成参数、生成结果 aside 加 aria-label |
| U12 | 生成页 `.segmented-hint` 对比度不足 | hint 使用 `--muted` |

### 验证

- axe-core 桌面：**13/13 页面 0 violations**；半途发现的三类遗漏（对象选择器
  选中行、模型树选中行、AI 视图 aside 地标）均复核清零。
- 智能视图统计卡 `getBoundingClientRect().y` 四张同为 217（修复前纵向堆叠）。
- 390px 13 页页面级横向溢出为 0。
- 核心文案扫描：一级页面正文已无 `no samples in the evaluation window`。
- 前端 `npm test` 115 passed；`tsc --noEmit` 与 `npm run build` 通过。
- 后端新增 SLO 空窗口中文 reason 回归断言。

### 下一轮候选（尚未处理）

- 检查弹窗、抽屉、表单校验、dirty 关闭/失败重试等交互路径的可用性。
- 权限总览右侧 `workspace_scope` 原始 JSON 在窄卡里逐字换行，可做结构化摘要。
- 运行页事件流大量重复 `controller.converged`/“未路由”，需评估分组/折叠/默认过滤。
- 移动端属性名 `last_report` 在表格中仍会从中间断词；需统一表格列窄屏策略。
- 键盘焦点顺序、aria-live、对照度以外的辅助技术检查（axe 未覆盖项）。

## Round 2 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U13 | 权限总览的 `workspace_scope` 在窄卡里是一长串 JSON，按字符断开难读 | 新增递归 `ScopeRuleView`：把 `all/any/not` 与叶条件渲染为“全部满足 / tenant_id 等于 context.tenant_id”；未知结构退化到原 JSON |
| U14 | 打开“新建指标”抽屉后焦点仍在背景，对话框没有 accessible name；Tab 可逃出，Esc 不能关闭 | 抽屉用 `aria-labelledby` 指向标题；挂载时把焦点移入、Tab/Shift+Tab 循环、Esc 关闭、卸载时恢复到触发按钮 |
| U15 | 确认框没有读取焦点入口且 Esc 无效（删除确认时焦点仍留在背景删除按钮） | 确认框默认聚焦“取消”、Tab 循环、Esc 关闭（关闭后恢复到触发按钮）；不改确认/取消的实际业务语义 |
| U16 | 390px 下本体属性标识 `last_report` 被拆成 `last_repo / rt` | 模型属性列 `.model-prop-name` 不拆词；窄屏表格改为横滚 8px，页面不溢宽 |
| U17 | 后台调度器每分钟写一条 `controller.cycle` 审计和 `controller.converged` 未路由事件，已把最近 500 条审计全淹没、运行页累计 8888 条未路由 | 健康 no-op 周期不再写审计/outbox；有提议、未收敛或从失败恢复时仍写。`controller_proposals_total/rejected` 聚合不受影响（无提议周期贡献 0） |

### 验证

- `tests/test_controller.py` 新增安静周期不增长 audit/controller event 的断言；既有修复/越线路径仍产审计与事件。
- 新开抽屉：focus 落在“关闭”，Tab 连续 15 次仍在 dialog，Esc 关闭后 focus 回到原触发按钮；axe 对打开抽屉 0 violations。
- 删除确认：默认 focus 在“取消”，Tab 15 次不逃出，Esc 关闭后 focus 回到删除按钮。
- 安全范围现在显示 2 个可读条件（`tenant_id 等于 context.tenant_id`、`workspace_id 等于 context.workspace_id`）。
- 桌面 axe：13/13 页面 0 violations；390px 本体属性名每个单行显示，页面无横向溢出。
- 前端 115 tests；`tsc --noEmit` + `npm run build` 通过。
- 重启主 API（8100）后实测 65 秒（覆盖一次 controller 周期）：最近 500 条审计中
  `controller.cycle` 与最近 50 条事件中的 controller 事件计数均无增长；SLO 空窗口
  reason 已为中文。旧噪声保留，见下方遗留。

### 遗留（历史数据）

- 本轮只阻止新的静默调度噪声；旧数据库里此前累计的 `controller.cycle`/`controller.converged` 不会自动清理，仍会出现在“操作记录 / 事件流”顶部。后续可提供“隐藏系统自动周期”的 UI 过滤器或一次性清理入口，不能静默删除审计证据。

## Round 3 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U18 | 历史遗留的 `controller.cycle` / `controller.converged` 仍占满工作台最近活动、操作记录与事件页；例如最近 500 条审计全是周期，工作台“最近活动”看不到用户操作 | 审计/事件列表 API 增加可选 `exclude_actions` / `exclude_types`，在存储层过滤后再按 limit 取最新。UI 默认隐藏日常调度周期，并显示“隐藏系统自动周期”勾选项；取消勾选可查看全部历史，不删除证据。 |
| U19 | 运行页、工作台和 DataQuality 的 `events_unrouted` 仍为历史周期累计值（8917），与新事件流显示的 16 条不一致 | 指标聚合不再把 `controller.converged` 调度心跳算入业务未路由积压；仍保留该事件历史，只从“待处理 backlog”口径排除。 |

### 实现与验证

- `audit.list(..., exclude_actions=...)` 同时支持 memory 与 SQLite；`EventLog.list(..., exclude_types=...)`；
  `/api/workspaces/{wid}/audit?exclude_actions=...`、`/events?exclude_types=...` 解析 CSV 参数。
- 所有 `api.audit()` 默认传 routine exclusion，所有 `api.events()` 默认传 routine event exclusion；
  工作台、对象总览、能力确认、操作记录、事件页以及近期事件入口都自动受益。
- 操作记录与事件页保留可取消勾选的“隐藏系统自动周期”；设置页明确标识仅隐藏
  controller 周期。
- 实测主 API：默认 `/audit` 5 条全是 controller；带 `exclude_actions=controller.cycle`
  返回 `smart_ui.generate / ontology.discard_draft / ontology.revise / intelligence.ask ...`。
  默认 `/events` 5 条全是 controller.converged；带 `exclude_types=...` 返回
  `deployment.pending / release.deployed / capability.invoked / ontology.revised ...`。
  `metrics.events_unrouted` 从 8917 修正为 16（真实未路由事件）。
- 新增 `tests/test_audit_noise_filter.py` 4 项：HTTP 过滤、SQLite 过滤、事件过滤、
  metrics 对 routine heartbeat 的口径。全量后端 **1484 passed, 3 skipped**。
- 14 个页面/关键 Tab 的 axe 复核全部 clean；前端 115 tests、tsc、build 通过；
  切换“隐藏系统自动周期”验证勾选状态和显示/隐藏都生效。

## Round 4 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U20 | 指标空态仍举 `Order.amount / order_amount / 订单金额` 这种当前工作空间不存在的例子；AI 抽屉仍问“余额不足的车辆”；应用智能体目标也沿用不存在的车辆余额 | 指标空态和指标表单占位符从当前本体选数值字段、维度、时间字段生成（当前实际为 `Section.length_km` / `operator_count`）；AI 抽屉和应用目标例子改用 `objectTypes[0]`，无对象时给中性例子。`copy.audit` 增加旧例子禁用回归断言。 |
| U21 | 命令面板打开后 Tab 会离开弹窗到背景（实测第 19 次聚焦 body），Esc 关闭后焦点停在 body，丢失原触发按钮 | 命令面板挂载时记录触发焦点；Tab/Shift+Tab 在输入框与结果之间循环；卸载时恢复触发按钮。打开时仍聚焦搜索框，Esc 由现有全局处理关闭。 |
| U22 | 打开命令面板后 axe 报告分组标题 `前往` 对比度 3.64，低于 4.5 | `.cmdk-group` 改用 `--muted` token，字号/字距不变；打开态 axe 复核通过。 |

### 验证

- 指标页空态当前输出：`对 Section.length_km 求和，按 name 分组`；表单占位符随来源对象/聚合方式变化（当前首个对象为 `operator_count / 运营单位数量`）。
- AI 抽屉当前 placeholder：`Operator 都有哪些？`，hint 同步为 `Operator/…`；无模型调用文案与 Drawer 可访问性不变。
- 命令面板：打开时 active 为搜索框；连续 30 次 Tab 仍在对话框内；Esc 关闭后 active 回到 `search-trigger`，再打开 axe 0 violations。
- 前端 115 tests（含新 copy 断言）、`tsc --noEmit`、`npm run build` 通过；15 个页面/关键 Tab 的 axe 仍全部 clean。

## Round 5 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U23 | 390px 下运行/权限等页的横向滚动表格用 Tab 无法进入，axe 报 `scrollable-region-focusable`（16 处手写 `.tablewrap.auto` 漏了 `tabIndex`，而 `TableWrap` 组件已带） | 为 16 个手写 `.tablewrap.auto` 全部补 `tabIndex={0}`，焦点进入后可键盘横向滚动；移动端 axe 15/15 页面 clean。 |

### 验证

- 390px：`operations` 跨页表格宽 620 / 可视 323；聚焦后按 ArrowRight 的 `scrollLeft` 从 0→40。
- 移动端 axe（390×844）遍历 15 个页面 / 关键 Tab：全部 clean（修复前 `operations`、`security` 各报 1 个 serious）。
- 前端 115 tests、tsc/build、`git diff --check` 通过。

## Round 6 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U24 | 工作台“最近活动/事件流”、设置“操作记录”、对象详情审计、能力执行审计、运行事件页都把 `smart_ui.generate`、`ontology.discard_draft`、`capability.invoked` 等内部码直接当标题展示 | 新增 `lib/auditLabels.ts`：常见审计动作与全部事件目录给中文短标签，未知码保留原码；工作台、设置操作记录、对象审计、能力审计、事件页统一使用。设置/事件详情保留原始码（次要行或 title）以便核对，过滤条件仍按原始码输入。 |

### 验证

- 工作台现在读作“生成智能视图 / 丢弃本体草稿 / 修订本体 / 本体问答 / 发布版本已部署 / 能力已调用”；运行事件表列同样中文化，鼠标 title 仍保留原码。
- 新增 `frontend/src/lib/auditLabels.test.ts` 2 项（常见码翻译、未知码回退），前端 16 个测试文件 **117 passed**。
- `tsc --noEmit`、`npm run build`、`git diff --check` 通过。
- 桌面与 390px 分别遍历 15 个页面/关键 Tab：axe 全部 clean；390px 页面均无横向溢出。

## Round 7 — 2026-12-25

### 本轮修复

| 编号 | 子视图中的可见/可访问问题 | 修复 |
|---|---|---|
| U25 | 390px 下“设置 · 系统自检”从 h1 跳到 h3（heading-order） | 该段落标题改为 `h2.h4`，字号样式不变，语义层级连续 |
| U26 | 390px 下“安全 · 成员与组织 / 身份与集成”的操作列 `<th />` 空标题，axe `empty-table-header` | 工作空间成员、关系元组、身份目录、Webhook、角色绑定 5 处空表头改为显式「操作」 |
| U27 | 桌面“AI视图 · 生成记录”的 `4 个视角` 副标题对比度仅 3.64（`.studio-row-sub` 使用 `--faint`） | 改为 `--muted` token，保持 10px 字号 |

### 验证

- 覆盖此前遗漏的二级 Tab：移动端 40 个 / 桌面端 31 个二级视图逐一 axe 扫描；修复后全部 clean。
- 修复前移动端发现 `settings` 的 heading-order、`security` 两处 empty-table-header；修复前桌面 `aiview` 生成记录发现 color-contrast。
- 前端 117 tests、tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 8 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U28 | SPA 所有页面共用 `OntoPlatform · 本体智能应用平台` 浏览器标题，多标签/历史里分不清页面 | Shell 根据当前导航与工作空间更新 `document.title`：`工作台 · 高速清分结算 · OntoPlatform`、`本体 · 高速清分结算 · OntoPlatform` 等；各页切换即时更新。 |
| U29 | 从已向下滚动的页面（如工作台）通过侧栏跳到同样较长的非懒加载页面（如 AI 助手）时，新页面保留旧 scrollY，标题被滚出视口（实测 scrollY=200、h1 top=-118） | 在 Shell 中监听导航/工作空间切换，无显式 focus 目标时执行 `window.scrollTo(0, 0)`；保留「工作台最近活动 → 操作记录定位」的 focus 例外，并由 Audit 的 scrollIntoView 继续定位。切换后 scrollY=0、h1 top=82；审计定位仍能滚动到对应记录。 |

### 验证

- 320px（WCAG reflow 宽度）15 个顶层页面以及全部二级 Tab（包含 Ontology 对象详情 Tab）均无页面级横向溢出，axe clean；本轮三档宽度最终复核：1440 / 390 顶层各 15/15 clean。
- 浏览器标题实测：工作台→本体→设置→运行依次更新为 `工作台 · 高速清分结算 · OntoPlatform` 等；无工作空间时自动省略工作空间段。
- 前端 117 tests、tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 9 — 2026-12-25

### 本轮修复

| 编号 | 不可见辅助技术问题 | 修复 |
|---|---|---|
| U30 | 表单/请求失败时视觉上出现红色错误条，但多数错误不是 live region，屏幕阅读器不会自动读出；字段级 error 也未标记 | `ErrorNote` 与 `Field` 的 `.field-error` 加 `role="alert"`；Application 发布问题、Capability 契约失败、OntologyWorkflow 导入/CQ/样例错误、ApplicationPages 加载错误补 `role="alert"`。QueryFeedback 等原有 alert 保持不变。 |
| U31 | 异步按钮点击后仅文本换成“处理中…”，没有 `aria-busy`，辅助技术无法知道操作正在运行 | 公共 `Btn` 在 busy 时输出 `aria-busy="true"`（非 busy 不输出）；文本、disabled 行为保留。 |

### 验证

- 新建指标空表单保存：`[role=alert]` 可在 DOM 中读取到「名称和来源对象必填」，抽屉保持打开（校验阻止保存），错误条自动播报语义成立。
- 网络节流到 1200ms 后点指标页刷新：按钮文本为「处理中…」、`aria-busy="true"`、disabled=true；请求完成后 aria-busy 移除、disabled=false。
- 1440 / 390 顶层各 15/15 axe clean；前端 16 个测试文件 **117 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 10 — 2026-12-25

### 本轮修复

| 编号 | 可见/可访问问题 | 修复 |
|---|---|---|
| U32 | 390px 关闭态侧栏仅用 `transform: translateX(-102%)` 移到屏外，`.side` 仍在 DOM 与无障碍树中；Tab 从页面开始会依次聚焦 13 个屏外导航按钮（x=-256），焦点不可见 | 移动端关闭态 `.side` 增加 `visibility:hidden`（关闭动画结束后隐藏），`.nav-open` 时立即 visible；`nav-burger` 增加 `aria-expanded` / `aria-controls="primary-nav"`，打开时名称变为「关闭导航」。 |
| U33 | 移动端点开导航后焦点仍留在被遮罩覆盖的 burger（DOM 位于侧栏之后），继续 Tab 会进入页面背景而不是侧栏 | nav-open 时记录 opener、把焦点移到当前 `aria-current` 导航项或首个可聚焦项；Tab/Shift+Tab 在侧栏内循环；Esc/遮罩/选择页面关闭时恢复 opener。 |

### 验证

- 修复前：Tab 第 2 个焦点起为 `工作台/本体/...`，`x=-256`，侧栏不可见；修复后关闭态 Tab 只进入可见页面控件，不再出现屏外侧栏。
- 打开后 activeElement 为当前「工作台」导航项、`aria-expanded=true`；连续 20 次 Tab 仍留在 `.side`；Esc 后 `nav-open` 取消、aria-expanded=false、active 回到 `nav-opener`，侧栏 visibility=hidden。
- 768px 13 个顶层页面截图巡检：无横向溢出，布局正常。
- 1440 / 390 顶层各 15/15 axe clean；前端 117 tests、tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 11 — 2026-12-25

### 本轮修复

| 编号 | 可访问性/交互问题 | 修复 |
|---|---|---|
| U34 | 全站 `role="tab"` 标签（设置、本体、能力、应用、运行、权限等）只有 Tab 顺序，ArrowLeft/Right、Home/End 没有反应，不符合 ARIA tab 的键盘预期 | App 的全局 keydown 处理会识别焦点所在的 `[role=tab]` 与所属 `[role=tablist]`：左右循环、Home 首个、End 最后；阻止页面滚动后聚焦并激活目标 Tab（click 触发原业务切换）。输入框等非 tab 焦点完全不受影响。 |

### 验证

- 设置分区：ArrowRight 从「模型服务」→「工作空间与成员」并更新 hash `settings?tab=workspace`；End →「关于」；Home →「模型服务」；ArrowLeft 从首个循环到最后一个。
- 本体对象详情：焦点在「属性 / 3」按 ArrowRight →「关系 / 2」。
- 前端 117 tests、tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 12 — 2026-12-25

### 本轮修复

| 编号 | 可见/可访问问题 | 修复 |
|---|---|---|
| U35 | AI视图的 `AI 生成台 / 生成记录` 和对象详情的 `总览 / 属性 / ...` tablist 没有 accessible name | 分别补 `aria-label="AI视图分区"`、`aria-label="对象详情分区"`；全站 top-level 页面现已无未命名 tablist。 |
| U36 | 从对象实例列表打开对象详情后一直停在 Loading；根因是详情抽屉调用无界 `GET /changes?after=0`，后端对全部保留的 change 逐条做安全脱敏，数千条变更导致请求 >15s 不返回；变更流水页也同样吊住 | 对象详情的「相关记录」改用已有的 `api.history(wid, ref, 12)`（精准取该对象历史）；后端 `changes_for` 先按 ref/source/target 过滤 raw changes，再只对匹配项做脱敏，避免对整条工作空间流水做策略计算。`visible_changes` 增加 limit 并传给 runtime `observe_changes(after, limit)`；`api.changes` 默认 `limit=200`，ChangesPanel 显式传 200，杜绝无界传输。 |

### 验证

- 修复前：`/changes?after=0` 与 `/state/history` 均 15s 超时，对象详情抽屉持续Loading。
- 修复后：`/state/history?...` 0.26s；对象详情抽屉 2.3s 内出现「总览 / 属性 / 业务规则 / 关系 / 相关记录 / 历史回读」，相关记录 1 条；变更流水加载出 2 条记录（涉及 52 个对象、可展开）。
- 新增 tests：visible_changes limit tail、changes_for 先过滤再脱敏（修复前后者会把全部 entries 传给 redaction）；`tests/test_history*` 14 项通过。
- 全量后端 **1486 passed, 3 skipped**；前端 117 tests/build、git diff --check 通过；主 API 8100 已重启加载新代码。
- 历史遗留：`/changes?limit=200` 仍要一次约 5s 对 102 条 create/link change 做安全脱敏；已不再超时/吊住，后续可单独评估批量脱敏优化。

## Round 13 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U37 | 「对象实例 · 变更流水」默认展开的第一条初始同步变更把 51 个新增对象和 50 个关系全部铺在一行，文本首尾粘连（`新增 A新增 B…`），并把 51+ 个按钮放进默认 Tab 顺序；顶部 summary 在默认已展开时仍写「展开 2 条记录」，文案与状态不符 | 抽出 `ChangeItems`：每条变更默认先显示前 12 项，末尾给「展开其余 N 项变更」按钮（aria-expanded），展开后「收起变更」；默认不再铺满整行，默认 Tab 焦点大幅减少。summary 改为中性的「共 2 条记录 · 涉及 52 个对象」。每项统一补全角间距，解决 `新增 A新增 B` 粘连。 |

### 验证

- 当前状态页初始大变更：默认显示 12 个「新增」对象 + 「展开其余 90 项变更」；点击展开后出现 51 个新增按钮（另有 1 个关联相关按钮），可点「收起变更」回到 12。
- 展开/收起前后 axe 均 clean；summary 不再出现误导性的「展开」。
- 前端 117 tests、tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 14 — 2026-12-25

### 本轮修复

| 编号 | 可见/可访问问题 | 修复 |
|---|---|---|
| U38 | 新建/编辑能力点「填入示例」会填入当前本体不存在的 `balance` 属性和 `passes` 关系；用户照示例创建后会得到无效能力 | 示例改为按「作用对象」当前本体动态生成：Python 用该对象实际数值属性（如 Section.length_km）和 `ctx.args.get("amount", 0)`；无数字属性时退化为只读实际文本属性（如 Operator.name），不再伪造 balance；workflow 用该对象实际出边关系（如 Section → has_gantry → Gantry），无关系时用通用 get。目标对象/本体变化后重新计算。 |
| U39 | 新建能力表单打开态 axe `label-content-name-mismatch`：按钮可见文字「移除」，aria-label 却是「删除参数 1」 | 改为「移除参数 1」，accessible name 与可见文本一致；打开态桌面/390 复测 axe clean。 |

### 验证

- 选择 Section：「填入示例」Python 使用 `length_km`；workflow 使用 `has_gantry` / direction out；选择 Operator 时 Python 只读取 `name`，不再出现 balance。
- 新建能力表单打开态 axe（1440 / 390）：均 clean。
- 前端 117 tests、tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 15 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U40 | 能力表单的「填入契约示例」仍固定使用 `status` / `balance` / `effects: ["balance"]`；在上一轮「填入示例」已改用实际字段后，契约示例还会生成不存在的属性 | 新增 `contractExampleFor(property, numeric)`：数值对象按实际字段生成 `gte 0` + `eq_prev_plus amount` + effects（如 Section.length_km）；字符串对象生成 `unchanged` 且 effects 为空（如 Operator.name）；未选对象时给出空约束骨架。EditCapability / CreateCapability 都按当前目标对象动态生成，原 `CONTRACT_EXAMPLE` 仅保留兼容导出。 |

### 验证

- 新建能力选 Section 填契约：property=`length_km`、postcondition=`eq_prev_plus amount`、effects=`["length_km"]`。
- 选 Operator：property=`name`、postcondition=`unchanged`、effects=`[]`。
- 未选对象：空 pre/post/effects + idempotent=true，仍是合法 JSON 契约。
- 新增 contract 单测 1 项；前端 16 个测试文件 **118 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 16 — 2026-12-25

### 本轮修复

| 编号 | 可见示例继续引用不存在的 balance 领域 | 修复 |
|---|---|---|
| U41 | 应用查询构建器占位 `low_balance / 余额不足`；`FilterRowEditor` 默认 `属性名，如 balance`；类型设计器派生表达式 `balance * 0.8`；权限·身份集成的异步任务仍写 `Vehicle.rebalance / Vehicle/V001`；应用页面过滤提示 `balance__lt` | 应用查询占位按所选对象动态生成（如 PassRecord → `pass_record_plate`、`通行记录列表`）；FilterRowEditor 默认改为「属性名」；类型派生示例改 `amount * 0.8`；异步任务示例改为当前真实 `Operator.settlement_scan / Operator/OP-JT`；页面过滤提示改 `amount__lt`。`copy.audit` 把这 5 个旧字符串列为禁用词，防止回退。 |

### 验证

- 全量前端源码 grep 无 `low_balance / balance__lt / balance * 0.8 / Vehicle.rebalance / 属性名，如 balance`。
- 前端 16 个测试文件 **118 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 17 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U42 | 工作台「业务世界状态 · 术语」把本体词汇表对象直接 `String(v)` 插值，8 个术语全部显示为 `运营单位 → [object Object]`、`路段 → [object Object]` 等（含 `[object Object]` 的整段可见文本） | 渲染 `v.concept`：`运营单位 → Operator`、`路段 → Section` 等；`copy.audit` 增加源码回归断言：Workbench 必须包含 `{v.concept}` 且不含 `{String(v)}`。 |

### 验证

- Workbench 不再包含 `[object Object]`；术语片段现在为 `运营单位 → Operator`、`清分结果 → SplitResult`。
- 其余 12 个顶层页面同样扫描无 `[object Object]`。
- 前端 16 个测试文件 **119 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 18 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U43 | 工作台「使用驱动」三个统计卡片的 footnote 仍显示原始动作码 `intelligence.ask` / `intelligence.agent` / `capability.invoke`，与全站已中文化的最近活动/审计标签不一致 | 三个 foot 改用 `auditActionLabel(...)`，分别显示「本体问答」「运行智能体」「调用能力」。 |

### 验证

- Workbench 可见文本中不再出现这三个原始 footnote；扫描 12 个其他顶层页面也未发现这些动作码（权限页的 `capability.invoke` 是授权动作矩阵本身的稳定 action key，保留原样）。
- 前端 16 个测试文件 **119 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 19 — 2026-12-25

### 本轮修复

| 编号 | 遗留性能问题 | 修复 |
|---|---|---|
| U44 | Round 12 遗留：初始 `/changes?limit=200` 约 5s，因为同一批初始 create/link 变更反复对相同对象、相同属性快照调用 `visible_properties`/PDP | `redact_changes` 在单次脱敏 pass 内增加两个局部缓存：`(ref, 属性快照)` → visibility、`ref` → 当前对象；只复用同一 pass 的结果，不跨请求缓存策略判断。语义/脱敏规则不变。 |

### 验证

- 同一数据量下 `/changes?after=0&limit=200` 三次实测：**1.72 / 1.83 / 1.71 s**（此前同一环境约 **5.35 s**），返回仍是 2 条记录、13,863 bytes。
- `/state/history?...` 0.26s → **0.16s**；对象实例页变更流水到表格 ready **0.82s**，仍是「共 2 条记录 · 涉及 52 个对象」，默认 12 个新增项。
- `tests/test_history` + `test_history_security` 14 passed；全量后端 **1486 passed, 3 skipped**；主 API 8100 已重启加载缓存。

## Round 20 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U45 | 数据页「映射与同步」的「最近检查」「最近变更」对已成功同步过的映射也永远显示「未返回」——`ListProjections` 只返回 projection 文档，从未附加 `last_check_at/last_change_at` | `ListProjections` 按 projection_id 汇总 projection_run：`last_check_at` 取最近 checked_at/finished_at，`last_change_at` 取最近 succeeded run 的 finished_at；无记录时字段保持空。前端无记录时改为更准确的「尚未检查 / 尚无变更」而不是「未返回」。 |

### 验证

- 主 API `/projections` 现在返回 `last_check_at = last_change_at = 2026-11-15T13:41:12+00:00`（清分结算投影）。
- 数据页该行显示本地时间 `2026-11-15 21:41:12（UTC+08:00）`，文本中不再有「未返回」。
- 新增 projection list 时间断言；全量后端 **1487 passed, 3 skipped**；前端 119 tests/build、`git diff --check` 通过；主 API 8100 已重启。

## Round 21 — 2026-12-25

### 本轮修复

| 编号 | 可见问题 | 修复 |
|---|---|---|
| U46 | 工作台与运行页 DataQuality 的「投递异常」显示「未返回」，而同一页顶部「事件投递」已有未路由/死信数；`data_quality` 对象本身不含这两个字段，实际值在 metrics.indicators 里 | `DataQuality` 新增可选 `indicators` prop：优先取 `quality.events_*`，缺失时回退到 `indicators.events_unrouted / events_dead_lettered`；Workbench 与 Operations 两个调用点传入对应 indicators。 |

### 验证

- Workbench / Operations 的「投递异常」现在均显示 **未路由 16 · 死信 0**；15 个顶层页面中「未返回」计数为 0。
- 新增 `DataQuality.test.tsx` 2 项：indicators 回退与 quality 字段优先；前端 **17 个测试文件 / 121 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 22 — 2026-12-25

### 本轮修复

| 编号 | 可访问性/交互问题 | 修复 |
|---|---|---|
| U47 | 权限页只有当前 active panel 有 DOM id，但每个 tab 都写 `aria-controls="security-panel-*"`；6 个非当前 tab 的 aria-controls 全部指向不存在的元素 | 只让当前选中的 tab 输出 aria-controls（其 panel 确有对应 id），非当前 tab 不输出悬空引用；激活后 panel 的 labelledby 仍完整。同时移除权限页重复的局部 Arrow 处理器，统一由全局 Tab 键盘逻辑处理。 |
| U48 | 若焦点落在 tablist 容器本身（许多 tablist 因横向滚动而 `tabIndex=0`），ArrowLeft/Right/Home/End 没有反应，必须再 Tab 到某个 tab 才生效 | 全局 key handler 支持两种焦点：在 `[role=tab]` 上从当前 tab 开始；在 `[role=tablist]` 容器上从 `aria-selected=true` 的 tab（否则第一个）开始；随后同样聚焦并激活目标。 |

### 验证

- 设置页 focus 到 tablist 容器（tabindex=0）按 ArrowRight：active 变为「工作空间与成员」，hash 更新为 `settings?tab=workspace`。
- 权限页切到任意 tab 后所有 `aria-controls` 引用都能在 DOM 找到，悬空引用 0；全局 ArrowRight 从第二个 tab 正常切到「成员与组织」。
- 前端 17 个测试文件 **121 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 23 — 2026-12-25

### 本轮修复

| 编号 | 嵌套弹窗的严重交互问题 | 修复 |
|---|---|---|
| U49 | 对象详情 Drawer 里点「删除对象」弹出 ConfirmDialog 后，Drawer 的全局 Tab 陷阱仍在监听：Tab 会在两个 dialog 间抢焦点；按 Esc 时 Drawer 与 Confirm 的监听都会触发，**确认框和整个对象详情一起关闭**。AI 抽屉内打开确认框同样受影响；App 的全局 Esc 还会关掉底层 AI 抽屉。 | 新增 `lib/modal.ts` 的 `topModal/isTopModal`（以 DOM 中最后挂载的 `[role=dialog][aria-modal=true]` 为栈顶）。Drawer / ConfirmDialog / CommandPalette 的 Esc+Tab 处理都只在自身是 topmost modal 时生效；App 仅在没有 modal 时用 Esc 关移动导航，CmdK 在已有非 palette modal 时不再叠开命令面板；CommandPalette 自己取得 topmost 状态下的 Esc 处理。 |

### 验证

- 对象详情打开删除确认（2 个 dialog）：连续 8 次 Tab 始终停留在最上层确认框；Esc 后只剩对象详情（1 个 dialog），再 Esc 才关闭详情（0）。
- 工作台 CmdK 开/关仍正常；有对象详情 Drawer 时 CmdK 不再叠开 palette；palette 内 Esc（焦点在选项上）正常关闭并把焦点还给触发按钮。
- 前端 17 个测试文件 **121 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 24 — 2026-12-25

### 本轮修复

| 编号 | 可访问性/交互问题 | 修复 |
|---|---|---|
| U50 | `Field` 只把标签文本复制成子控件的 aria-label，`label` 本身没有 for；点击可见标签不会聚焦输入框，label 和控件在 DOM 中没有程序化关联 | Field 用 `useId` 为直接子控件生成/复用 id 并让 `label htmlFor` 指向第一个直接输入控件；仍保留每个控件的 aria-label（已有自定义 aria-label 不覆盖）。多直接输入控件分配唯一后缀 id，避免重复 id。 |

### 验证

- 新建指标弹窗：`指标名称` label.for 指向真实 input id，点击标签后 activeElement 的 aria-label 为「指标名称」。
- 新增 `Field.test.tsx` 2 项（普通标签、非字符串标签）；前端 18 个测试文件 **123 passed**；tsc/build、`git diff --check` 通过；15 个顶层页面 axe clean。

## Round 25 — 2026-12-25

### 本轮修复

| 编号 | 可访问性/表单问题 | 修复 |
|---|---|---|
| U51 | Field 的 hint / error 只有视觉文本，没有和直接输入控件的 aria-describedby 关联；错误时 input 也没有 aria-invalid，读屏聚焦控件时听不到提示/错误原因 | Field 为 hint/error 生成稳定 id，把它们的 id 合并到直接输入控件的 aria-describedby（保留原有值）；有 error 时补 aria-invalid=true（已有值不覆盖）；hint/error span 带对应 id。 |

### 验证

- 新建指标弹窗的 `指标标识` input aria-describedby 指向 `稳定英文短名；编辑时不能改。` 对应 hint 元素。
- 新增 Field 第 3 项组件测试：aria-describedby 同时指向 hint/error，aria-invalid=true，role=alert 保留。
- 前端 18 个测试文件 **124 passed**；tsc/build、`git diff --check` 通过。

## Round 26 — 2026-12-25

### 本轮修复

| 编号 | 可见/易用性风险 | 修复 |
|---|---|---|
| U52 | 在 Drawer 表单中已输入/修改内容后，点关闭 X、点遮罩或按 Esc 会直接丢弃内容，没有任何确认；尤其指标、数据源、映射等表单 | 公共 Drawer 增加通用 dirty 检测：挂载时记录直接控件快照，监听 input/change（以及 drawer-body 内按钮点击后的快照变化）；dirty 时 Esc/遮罩/关闭按钮统一弹现有 ConfirmDialog「放弃未保存的修改？」并提供「放弃修改」；未修改时保持原直接关闭行为。保存成功走原有 onSaved，不受该确认拦截。 |

### 验证

- 新建指标未修改按 Esc：直接关闭（1→0 dialog）。
- 输入「指标名称」后按 Esc：先弹「放弃未保存的修改？」（2 dialog）；再按 Esc 只关确认框，原指标表单仍在；再次 Esc 再弹确认；点「放弃修改」后两个 dialog 都关闭。
- 此前的嵌套 modal topmost 规则保证新确认框出现时 Drawer 的 Tab/Esc 不再抢焦点/误关闭。
- 前端 18 个测试文件 **124 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 27 — 2026-12-25

### 本轮修复

| 编号 | 新工作空间可见问题 | 修复 |
|---|---|---|
| U53 | 全新空工作空间的工作台显示黄色「部分概览数据加载失败」，把「还没有本体」「业务世界还没启动」这两个正常 onboarding 状态当成接口错误，还给出「重试概览」 | 新增 `isExpectedEmptyWorkspaceMessage` 识别这两条由 API 层本地化的预期状态；Workbench 的 `safely` 只把真正的异常放入 partialErrors。空空间不再出现失败 banner，原有的「业务世界还没启动」空态和去发布本体 CTA 仍保留。真实错误仍显示。 |
| U54 | 空工作空间的智能视图 / AI视图显示「智能视图接口不可用：这个工作空间还没有本体…」——把尚未建模说成接口故障 | 若 meta.error 是预期的裸空本体状态，直接显示「这个工作空间还没有本体：请先到『本体』页创建。」；真正异常仍保留「接口不可用」前缀。 |
| U55 | 空工作空间的能力空态和新建/编辑能力表单仍举旧领域例子「给车辆账户充值」「车辆充值」「recharge」 | 改成本领域无关且与当前操作对应的文案：先选择作用对象、声明输入契约和执行方式；示例改为更新对象状态 / update_status；说明占位为说明动作的结果和影响。 |

### 验证

- 在临时空工作空间（随后已删除，removed_documents=90；工作空间列表恢复只有高速清分结算）逐页检查：
  - Workbench 的失败 banner=`false`；无「接口不可用」；无旧车辆充值文案。
  - SmartUI / AIView 无「接口不可用」，直接显示「这个工作空间还没有本体：请先到「本体」页创建。」。
  - Capability 空态显示新的引导句。
- 已填充的「高速清分结算」工作台 banner 仍为 false。
- 新增 emptyWorkspace 2 项单测；前端 **19 个测试文件 / 126 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 28 — 2026-12-25

### 本轮修复

| 编号 | 空工作空间的下一步 | 修复 |
|---|---|---|
| U56 | Round 27 把 SmartUI / AIView 的「还没有本体」从红色接口错误变成普通文字后，下面仍只有无意义的「重试」；Metrics 同样显示 ErrorNote + 重试，空空间用户看不出应立即去哪里 | `ErrorNote` 增加可选 `tone="warn"` 与 `retryLabel`：预期空态使用 amber 警示样式 + `role=status`（非紧急 alert），按钮改为「去创建本体」并导航到 ontology；真实错误保持红色 `role=alert` +「重试」。SmartUI / AIView / Metrics 对 expected empty message 使用该分支，Metrics 同时避免重复展示同一空态。 |

### 验证

- 临时空工作空间（已删除）：SmartUI / AIView / Metrics 均出现 `banner warn` + `role=status`，文字「这个工作空间还没有本体：请先到「本体」页创建。」，按钮「去创建本体」；无「重试」。
- 点击 AIView 的「去创建本体」后 hash 变为 `#/w/45e5a0a4403f/ontology`。
- 真实错误仍为 banner err / role alert / 重试（组件测试）。
- 新增 ErrorNote 2 项测试；前端 **20 个测试文件 / 128 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 29 — 2026-12-25

### 本轮修复（嵌入的 standalone 智能视图）

此前 page-level axe 不会进入 `/smart-ui/` iframe。直接打开同一个 standalone 页面做 axe，发现 60 个对比度失败和 4 个 landmark/region 失败：

| 编号 | 可见/可访问性问题 | 修复 |
|---|---|---|
| U57 | SmartUI 独立渲染页的 muted (#7e776b)、muted-2 (#a39b8d)、clay (#9a5944) 在暖背景上多处只有 3.45–4.21:1，涉及侧栏、编译链路、提问栏、标签等 60 个节点 | 新增 `web/smart-ui/assets/accessibility.css` 并在 index.html 最后加载：将 `--muted: #665f54`、`--muted-2: #686157`、`--clay: #854c39`。新 token 在所有观测背景（#ece8df/#f3f0e9/#f6f2e9/#faf8f3/#fbf9f4/#efe0d8）≥4.5:1。 |
| U58 | `.question-bar` 的 SOURCE QUESTION 区段在 `<main>` 之外且 section 无名称，axe region 报 4 个节点未落在地标内 | 在 standalone index.html 加极小的加载后观察脚本：给 `.question-bar` 设置 `aria-label="业务提问"`，使其成为有名称的 region；不改变视觉。 |

### 验证

- 直接加载 `/smart-ui/?workspace=cef04aaed58b&api=...`：修复前 axe = color-contrast 60 nodes + region 4 nodes；修复后 **axe clean**（1440 与 390 均是），390 无横向溢出。
- 计算值 `--muted` = #665f54，`.question-bar` aria-label = 业务提问。
- 新增 `tests/test_smart_ui_static_a11y.py`（AA 对比度 + 地标标记）；全量后端 **1489 passed, 3 skipped**；前端仍 20 文件 / **128 passed**；`git diff --check` 通过；主 API 8100 正常。

## Round 30 — 2026-12-25

### 本轮修复（SmartUI 独立渲染页的编译链路抽屉）

直接打开 standalone SmartUI 后点击「打开编译链路」，在默认页之外发现：

| 编号 | 可访问性/交互问题 | 修复 |
|---|---|---|
| U59 | 编译链路抽屉（`.inspector`）为无 dialog 语义的 `<aside>` 覆盖层；关闭图标按钮无名称（axe button-name）；打开后焦点没有进入抽屉，Tab 可以离开；按 Esc 不关闭；关闭后不恢复触发按钮 | 将编译产物中的 inspector 根元素改为 `div[role=dialog][aria-modal=true]`，保留 `aria-label=编译链路`；编译产物给关闭图标加 `aria-label=关闭编译链路`，并用 `?v=2` 刷新被缓存的旧 JS。新增 `assets/accessibility.js`：打开后聚焦抽屉内第一个可操作项（关闭按钮），Tab/Shift+Tab 在抽屉内循环，Esc 点击关闭，关闭后恢复触发按钮焦点；若未来 bundle 重新生成回 `<aside>` 则回退到 `role=region` 且不标 aria-modal（避免 aria-allowed-role 错误）。 |

### 验证

- 打开 inspector：tag=DIV、role=dialog、aria-modal=true、aria-label=编译链路、active=关闭编译链路；axe 在 drawer 打开状态 clean。
- 连续 6 次 Tab 仍留在 drawer 内；Esc 后 drawer 关闭且焦点回到 `inspect-trigger`；关闭后默认页 axe 仍 clean。
- 新增静态 bundle dialog 断言；定向测试 47 passed；全量后端 **1490 passed, 3 skipped**；`git diff --check` 通过；主 API 8100 正常。

### 下一轮候选

- standalone 身份切换 popover 打开状态仍有 1 个无名称关闭图标 + 3 个 landmark/region 节点（已在 Round 31 修复）。

## Round 31 — 2026-12-25

### 本轮修复（SmartUI 身份与动作权限 popover）

| 编号 | 可访问性/交互问题 | 修复 |
|---|---|---|
| U60 | 点击角色 chip 弹出的 `.identity-popover` 没有 dialog/region 语义（axe region 3 节点）；关闭图标无名称（button-name）；打开后焦点留在触发按钮，没有 Tab 陷阱，Esc 不关闭 | 编译产物中 popover 根改为 `div[role=dialog][aria-modal=true][aria-label=身份与动作权限]`，关闭图标加 `aria-label=关闭身份与动作权限`。`accessibility.js` 抽出通用 overlay guard：打开后聚焦第一个可用身份选项（不选 disabled 当前身份），Tab/Shift+Tab 留在 popover，Esc 点击关闭，关闭恢复 role-chip 焦点；同时给 `.role-chip` 设置 `aria-controls=identity-popover`、`aria-haspopup=dialog`，关闭时移除 aria-controls。JS bundle cache 版本 bump 到 `?v=3`，accessibility.js `?v=2`。 |

### 验证

- 打开身份 popover：`role=dialog`、`aria-modal=true`、`aria-label=身份与动作权限`、关闭按钮 aria-label 完整；当前焦点为第一个可用身份选项并位于 popover 内；axe popover 打开状态 clean。
- 连续 10 次 Tab 仍在 popover 内；Esc 后 popover 关闭、焦点回到 role-chip、aria-expanded=false、aria-controls 已移除；关闭后 axe clean。
- inspector 仍为 dialog 且 axe clean，无回归。
- 新增静态 popover 断言；定向测试 48 passed；全量后端 **1491 passed, 3 skipped**；`git diff --check` 通过；主 API 8100 正常。

## Round 32 — 2026-12-25

### 本轮修复

| 编号 | 容易被 axe 漏掉的对比度问题 | 修复 |
|---|---|---|
| U61 | 主控制台 input/textarea 的 placeholder 使用 `--faint`，axe 不评估 `::placeholder`：实际生效的 studio.css 覆盖值是 #758993，在白底 3.65:1、在 #f8fafb 3.48:1、在 #edf2f4 3.23:1；styles.css 的 #a49e92 同样仅 2.66:1。`.faint` 文字也有同级问题 | 两层 token 都修正为 AA：styles.css `--faint: #706a60`、studio.css `--faint: #5b707a`。修正后实际 computed placeholder `rgb(91,112,122)`，在白 / #fbfaf8 / #f4f7f8 / #f8fafb / #f1efe9 / #edf2f4 上全部 ≥4.5:1。 |

### 验证

- 本轮先用 styles.css 修改后实测 computed 仍是 #758993，定位到 main.tsx 后加载的 studio.css 覆盖；两层都修后 computed `--faint` = #5b707a，Settings token 输入的 `::placeholder` 实测 rgb(91,112,122)，背景 rgb(255,255,255)。
- 新增 `a11y.tokens.test.ts`：读取 styles.css + studio.css，两个 `--faint` 在全部观察到的主/studio 浅色背景 ≥4.5；同时断言 placeholder 使用 var(--faint)。
- 前端 **21 个测试文件 / 129 passed**；tsc/build、`git diff --check` 通过；Settings axe clean；主 API 8100 正常。

## Round 33 — 2026-12-25

### 本轮修复

| 编号 | 可见/键盘交互问题 | 修复 |
|---|---|---|
| U62 | 在侧栏用键盘激活导航后，焦点仍留在 `.side` 的导航按钮上，按 Tab 继续走侧栏而不是新页面；SPA 切页没有把焦点交给新内容 | Shell 记录上一个 `{nav,wid}`；路由变化且焦点来自侧栏 / nav-burger / 旧内容 / body（且没有 modal、没有 audit focus）时，在下一帧把焦点移到 `#main-content` 内的 h1（必要时加 tabindex=-1）。命令面板切页同样落到新 h1；点击工作空间选择等焦点在 topbar 控件时不抢焦点。 |
| U63 | 移动端侧栏打开时，点击**当前页**的导航项，`nav` 字符串没变、`useEffect([nav])` 不触发，侧栏菜单保持打开；用户必须再点遮罩或汉堡 | SideNav 接收 `onNavigate`，每个 nav-item 点击先 `setNavOpen(false)` 再 `go(it.id)`；当前页点击也会关闭菜单。 |

### 验证

- 桌面 1440：Sidebar「本体」focus+click 后 activeElement 为新页面 H1「本体」，位于 `#main-content` 内，hash=ontology。
- 命令面板选「工作台」：最终 activeElement 为新页面 H1「高速清分结算」，hash=workbench。
- 移动端 390：打开侧栏点当前页「工作台」→ `.nav-open` 变为 false；点其他页「设置」→ 菜单关闭且焦点落到 H1「设置」、main 内。
- 首次 hash 深链加载的重定向也会聚焦到新页面 H1（正常落点）。
- 前端 **21 个测试文件 / 129 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 34 — 2026-12-25

### 本轮修复

| 编号 | 可访问性/反馈及时性问题 | 修复 |
|---|---|---|
| U64 | Toast 外层固定 `role=status aria-live=polite`，错误 toast（kind=err）也被当作非紧急状态，屏幕阅读器可能等到当前句子结束才读；大段内容时容易错过失败原因 | ToastStack 去掉外层的 role/live，按每条 toast 设置语义：err 使用 `role=alert`，ok/warn/空 kind 使用 `role=status`，每条 `aria-atomic=true`。关闭按钮仍可键盘操作。 |

### 验证

- 新增 `ToastStack.test.tsx`（SSR）：err toast=alert、ok toast=status，容器无 role=status。
- 实测 Settings 空工作空间名点「创建并进入」→ `.toast.err` role=alert、aria-atomic=true；`.toasts` 容器无 role、无 aria-live。
- 前端 **22 个测试文件 / 130 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 35 — 2026-12-25

### 本轮修复

| 编号 | 键盘/屏幕阅读器问题 | 修复 |
|---|---|---|
| U65 | 命令面板的输入框是普通 textbox，但结果用 role=listbox/option、↑↓ 会改变选中项；输入框没有 combobox 角色、aria-controls、aria-activedescendant，读屏不知道当前高亮项；分组只是无名称的 div | 输入框改 `role=combobox` + `aria-expanded=true` + `aria-autocomplete=list` + `aria-controls=cmdk-list` + 动态 `aria-activedescendant`；listbox 增加 id；每个 option 增加 `cmdk-opt-${filteredIndex}` id；视觉分组 div 增加 `role=group aria-label={group}` 并把视觉组标题标 aria-hidden 避免重复朗读。 |

### 验证

- 打开 CmdK：input role=combobox、aria-controls=cmdk-list、aria-activedescendant=cmdk-opt-0、该 option aria-selected=true。
- ArrowDown 后 aria-activedescendant=cmdk-opt-1，指向「本体」且 aria-selected=true；axe palette 状态 clean。
- 输入不存在查询后 aria-activedescendant 被移除，空态可显示。
- 前端 **22 个测试文件 / 130 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 36 — 2026-12-25

### 本轮修复

| 编号 | 键盘可访问性/效率问题 | 修复 |
|---|---|---|
| U66 | AI 生成台的「数据范围实例」listbox 内所有 option 都是 Tab 可达（6 个实体就是 6 个 Tab 停靠），但 listbox 不支持 ↑↓/Home/End；键盘用户必须逐个 Tab 过完选项 | 改为 roving tabindex：默认焦点/当前选中实例中恰有一个 `tabIndex=0`，其余 -1；若选中实例因筛选不可见则回退到「平台默认焦点」可 Tab。listbox 支持 ArrowUp/ArrowDown/Home/End 移动焦点；搜索输入框按 ArrowDown 聚焦第一个 option。 |

### 验证

- AIView / 数据范围实例：6 个 option 中仅 1 个 tabIndex=0。
- 输入框 ArrowDown →「平台默认焦点」；option 上 ArrowDown →「鲁A12345」；End →「鲁C·00001」；Home →「平台默认焦点」。
- 搜索无结果后只剩 1 个 option 且 tabIndex=0，仍可键盘访问。
- 前端 **22 个测试文件 / 130 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 37 — 2026-12-25

### 本轮修复

| 编号 | 键盘浏览效率问题 | 修复 |
|---|---|---|
| U67 | 大多数 tablist 的所有 tab 都是 Tab 可达（例如 Application 组成 8 个、Security 7 个、Ontology 5 个），进入 tablist 后要多次 Tab 才能越过；只有 Security 手动做了 roving tabIndex | Shell 增加全局 tablist 同步 MutationObserver：每个 `[role=tablist]` 仅让当前 `aria-selected=true` 且可用的 tab 保持 `tabIndex=0`，其余 -1；若当前 tab disabled 或无选中则选第一个可用的；监听 children + aria-selected/disabled 变化，点击/箭头/抽屉内 tab 都能即时更新。与既有全局 Tab 箭头键盘逻辑兼容。 |

### 验证

- 多页面扫描：Capability 3 / Application 1+8 / Operations 5 / Settings 5 / Security 7 / Ontology 4+5 / AIView 2 个 tablist，全部恰好 1 个 `tabIndex=0`；StateBrowser 打开对象详情后，六个 tab 中仅「属性」为 tabIndex=0。
- Settings：点「模型服务」后仅该 tab 为 0；ArrowRight → active/selected 都变为「工作空间与成员」，tabIndex=0 随之转移。
- 前端 **22 个测试文件 / 130 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。

## Round 38 — 2026-12-25

### 本轮修复

| 编号 | 窄屏可见问题 | 修复 |
|---|---|---|
| U68 | 在 320px 宽查看工作台时，审计行 button 继承 UA 的 `white-space: nowrap`，长审计时间/对象标识把内容撑出卡片：document scrollWidth 338 > 320（18px 横向溢出） | `.audit-row` 增加 `white-space: normal`（已有 `overflow-wrap:anywhere` 继续保证长标识可断行）；审计行按钮内文本可换行，不再撑宽页面。 |

### 验证

- 本轮对 15 个顶层页面做回归扫描：1440 / 390 下 axe 全 clean；320 下发现 Workbench overflow 18px，修复后再扫 15 页全部 `scrollWidth <= 320`。
- 前端 **22 个测试文件 / 130 passed**；tsc/build、`git diff --check` 通过；主 API 8100 正常。
