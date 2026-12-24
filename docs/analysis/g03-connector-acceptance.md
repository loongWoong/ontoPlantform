# G03 远程连接器验收矩阵

测量时间：2026-12-24。当前会话未连接 MySQL、Trino、Elasticsearch 或外部 REST，
因此**没有把本地 mock 测试当成真实服务验证**。可复核的机器报告在
[g03-connector-acceptance-measurement.json](g03-connector-acceptance-measurement.json)。

运行：

```bash
export PYTHONPATH=.:src:../ontoRK/src
python3 tests/manual/g03_connector_acceptance.py \
  --json docs/analysis/g03-connector-acceptance-measurement.json
```

## 当前状态（4 种连接器 × 7 个维度 = 28 项）

| 连接器 | 驱动 | 认证 | TLS | 字段映射 | 分页 | 超时 | 限额 |
|---|---|---|---|---|---|---|---|
| MySQL | 待验（pymysql 未安装） | 待验 | 待验 | 待验 | 待验 | 待验 | 待验 |
| Trino | 待验（trino 未安装） | 待验 | 待验 | 待验 | 待验 | 待验 | 待验 |
| Elasticsearch | 驱动已具备（标准库 HTTP），连接待验 | 待验 | 待验 | 待验 | 待验 | 待验 | 待验 |
| REST | 驱动已具备（标准库 HTTP），连接待验 | 待验 | 待验 | 待验 | 待验 | 待验 | 待验 |

报告 `pending_count=28`，`live_checks_run=false`；所有 checks 均不是 `verified`。
当前环境 `ONTO_QUERY_PROFILES` 为空，未列出任何真实 host 或凭据。

## 本地合同/分支测试（不等同于真实源验收）

- MySQL / Trino / Elasticsearch：`tests/test_zero_etl.py::test_remote_profiles[...]` 用 mock 驱动验证 profile 的 workspace/kind 绑定、SQL 参数化、排序/limit 与 Elasticsearch query/size 下推；`test_remote_timeouts_do_not_become_generic_connector_errors` 验证连接/搜索超时映射为 `QuerySourceTimeoutError` 而非泛化错误。
- REST：`tests/test_zero_etl.py::test_rest_contract` 验证 scan-v1 字段/过滤/完整性错误的响应合同；`tests/test_query_pushdown.py::test_unsupported_connector_operations_have_explicit_reasons` 验证 REST 不支持 sort/aggregate 时显式拒绝。
- 这些是 mock/响应合同证据；真实认证、TLS 证书与证书校验、真实索引/字段映射、真实分页游标、服务端超时和资源限额仍未验证。

## 进入已连接环境后的必做验收

1. 按 `docs/analysis/zero-etl-usage.md` 配置**只读**账号与 `ONTO_QUERY_PROFILES`（MySQL/Trino/Elasticsearch），不要在前端保存密码；REST 数据源在目标工作空间配置。
2. 重新运行脚本，确认对应 kind 的 `live_environment.connected=true`，并在目标部署逐项执行：驱动连接、认证失败/成功、TLS 验证（含自签证书拒绝）、字段映射及类型转换、分页/limit、连接/查询超时、服务端配额/限额。
3. 只有真实结果通过后才把对应 check 改为 `verified`；在此之前保留本矩阵的 `pending_live_verification`。当前的自动报告只负责诚实显示状态，不自动把配置存在解释为已验证。
