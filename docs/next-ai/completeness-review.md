# 任务真实性与验收修复记录

本轮基于 5612984 复查。原 120 个勾选记录保留作实施历史。下表单列已验证范围，不以工单数计算发布完成率。

## 运行约定

在工作台展开「分步查询对象」，选择类型、新建查询、逐步执行。可将任务编号和一小时授权引用交给已拥有工作空间编辑权限的账号。接手者通过自己的身份调用任务进度和恢复接口。移交范围为查看进度、继续查询，未授予读取任意证据、批准变更或代替原用户写入的权限。

开发者使用同一工作空间下的接口。先 POST `context/resolve` 建立任务，再 POST `task-plan` 传模板 ID、inputs 和 context_ref。检查 missing、ambiguous、execution_inputs 和 manual_steps。缺少自动执行条件时按提示补齐并重新规划。POST `task-plan/instantiate` 后，用 `task/{id}/progress` 读取最新检查点，POST `task/{id}/resume` 每次推进一步。工作流与上下文采用同一任务号。没有上下文的独立工作流通过 `task-run/{id}/resume` 推进。

旧版占位模板必须重新规划。补参或变更基线后重新预览。发布对象为不可变 release ID，部署前的确认有效期为十分钟。业务动作和诊断修复需要另一个编辑者在业务动作服务批准请求，单独提交 approve_step 无效。执行结果未知时先按 receipt_ref 对账，不要创建新任务重复执行。

## 十个模板的实际验收边界

| 模板 | 验收输入 | 检查结果与限制 |
|---|---|---|
| connect_data | 已配置的 source ID 和 dataset | 测连接、读结构与样例，确认后生成元数据快照。不会新建凭据或复制整表 |
| create_ontology | 空工作空间、name、objects、可选 relations | 写入对象和关系并校验，读取 validated 状态，不自动发布 |
| configure_mapping | source、draft_ref、asset、object_type、mappings、key_fields | 保存映射草稿，确认复合键，重验全量范围。样本截断或存在阻塞项不得成功 |
| publish_ontology | version 为已有发布快照 ID | 检查版本、能力依赖和基线，确认后真实部署，复读 active 指针及摘要。不存在的版本必须失败 |
| query_objects | object_type、可选 filters 和 limit | 执行两次授权查询，比较当页对象摘要和数量。前端默认首 50 行 |
| analyze_anomaly | object_type、object_refs、rule_version | 以指定规则试运行并核对证据，存在未知结果时阻断。暂不推断统计异常模型 |
| build_dashboard | title、query_refs，可附 dimensions、metrics | 引用已保存查询，生成、编译和预览草稿，核对查询绑定。正式应用发布仍须独立审批 |
| create_rule | name、object_type、结构化 condition、object_refs | 创建规则草稿、试运行、确认版本并发布。自动处置需另行授权 |
| execute_action | capability_id 传已注册业务动作 action_ref，target、args | 独立审批、按任务去重、读取回执和后置状态。回归使用隔离内存处理器 |
| diagnose_repair | symptom、object_ref、rule_version、action_ref、args | 先证实命中，再审批修复，回读后用同版本规则证实命中消失。未提供结构化修复条件时转人工 |

业务校验见 [模板执行测试](../../tests/test_template_execution.py)。用例使用独立工作空间，外部生产源、真实资金操作和生产发布均未执行。

## 可复现实验

在仓库根目录设置 PYTHONPATH，确保相邻 ontoRK 源码可用。下列命令只使用内存工作空间、本地模型和合成数据。

```sh
export PYTHONPATH=.:src:../ontoRK/src
python -m pytest -q tests/test_template_execution.py tests/test_task_handoff.py tests/test_ci_orchestrator.py
python scripts/verify_model_queries.py --output /tmp/query-offline.json
python scripts/verify_model_queries.py --model metabook-qwen:1.5b --output /tmp/query-live.json
python scripts/verify_model_queries.py --replay docs/next-ai/evidence/query-live.json --output /tmp/query-replay.json
```

高速收费、融资租赁、设备运维合计 8 个对象类型。[无模型](evidence/query-offline.json)、[本地 1.5B 模型](evidence/query-live.json)、[真实输出回放](evidence/query-replay.json) 分别通过 8/8。模型仅从有限集合选择对象类型，问题直接使用类型说明。无模型组直接指定对象。标准答案为独立样本记录计数。结果不能代表自然语言多轮任务、强模型矩阵或新人使用时长。

## 发布门禁

发布预检读取受信 CI 管理者提供的仓库变量 ONTO_RELEASE_REPORTS。顶层 commit 必须等于本次 GITHUB_SHA，reports 按 FIXTURES 中的三个行业键分别提供报告列表。每行业均须满足 [检查脚本](../../scripts/check_release_reports.py) 的八组报告、当前样本摘要、时间、证据引用和发布阈值要求。model_matrix 的 source 必须为 live，四组成功率均须提供 numerator 与 denominator。模拟矩阵仅检查评测程序，不能充当发布证据。

本地核对命令为 `python scripts/check_release_reports.py --commit "$(git rev-parse HEAD)" reports.json`。本轮使用合成报告验证通过、缺失和模拟阻断分支，未配置远端变量。完整真实报告缺失时，手动及版本标签预检会失败。该校验信任仓库变量维护人，尚未实现独立证据签名或自动收集所有套件结果。

## 待补验收

- 外部 MCP 多步骤写入仍需按动作单独设计委托范围。当前仅允许代理继续对象查询和规则分析。
- 未完成十个模板的四模型重复运行、所有前端路径和真实新人计时，不能宣称达到总计划发布标准。
- 工作流进程在业务写入与检查点回写之间崩溃时，仍需核对外部收据并人工恢复。拒绝对正在执行的模板重复派发。

## 本轮回归记录

- 后端全量 pytest 通过 1699 项，跳过 3 项。模板业务验收文件含 13 项用例。
- 前端 Vitest 通过 22 组、130 项。TypeScript 类型检查与生产构建通过，Vite 提示存在超过 900 kB 的压缩后代码块。
- 工作台浏览器测试使用临时 HTTP 服务、隔离内存工作空间和无头 Chrome。调整服务监听队列后连续三轮通过新建查询、签发授权、撤销授权、五步执行和复核 2 条车辆记录，未再观察到初始并发请求重置。
