# 市政井盖代件到货订阅的数据处理

- 领域 AI/ML / 搜索与推荐

## 功能模块

| 模块 | 操作 | 对外入口 | 核心文件 | 测试 |
|---|---|---|---|---|
| M1 词典与上下文 | 输入“井框替换”，查找当前有效叫法“检修井盖”并保留位置。 | lexicon | `src/coverwatch/cover_aliases/contracts.py` `src/coverwatch/cover_aliases/phrases.py` `src/coverwatch/cover_aliases/service.py` | `tests/test_cover_aliases.py` |
| M2 目录增量与签发 | 管养仓配员隔离坏行，签发或恢复市政管养井盖缺货订阅相关名册。 | stage、publish、restore、retract | `src/coverwatch/stock_notices/contracts.py` `src/coverwatch/stock_notices/changes.py` `src/coverwatch/stock_notices/service.py` | `tests/test_stock_notices.py` |
| M3 准入和限制 | 井框跨度与承载标识需要供应商双重核验。窗口与限制版本按请求时刻读取。 | restrictions | `src/coverwatch/road_specs/contracts.py` `src/coverwatch/road_specs/eligibility.py` `src/coverwatch/road_specs/service.py` | `tests/test_road_specs.py` |
| M4 候选发现 | 在可见条目上构建倒排表，结合当前业务的第二个候选来源。 | restock | `src/coverwatch/replacement_search/contracts.py` `src/coverwatch/replacement_search/matching.py` `src/coverwatch/replacement_search/service.py` | `tests/test_replacement_search.py` |
| M5 特征兼容 | 按采样和到达双时点读取到货小时，并提供明确的目录兜底。 | observations | `src/coverwatch/arrival_feed/contracts.py` `src/coverwatch/arrival_feed/history.py` `src/coverwatch/arrival_feed/service.py` | `tests/test_arrival_feed.py` |
| M6 业务裁决 | 按照目录、匹配证据和实测信号编排受已签收通知去重的到货提示。 | restock | `src/coverwatch/subscription_order/contracts.py` `src/coverwatch/subscription_order/selection.py` `src/coverwatch/subscription_order/service.py` | `tests/test_subscription_order.py` |
| M7 签发和回读 | 生成受已签收通知去重的到货提示的可追溯摘要，根据实时生效版本校验反馈与回读。 | receipt、feedback | `src/coverwatch/received_notices/contracts.py` `src/coverwatch/received_notices/audit.py` `src/coverwatch/received_notices/service.py` | `tests/test_received_notices.py` |

## 边界与回归验证

| 编号 | 场景 | 常见错误 | 处理方式 | 实现 | 用例 |
|---|---|---|---|---|---|
| TRAP-19 | 同一短语有多个词条 | 解析顺序左右最终词 | 显式优先级和稳定平局规则 | `src/coverwatch/cover_aliases/service.py` | `tests/test_cover_aliases.py::TestGlossary::test_competing_rules_have_deterministic_priority` |
| TRAP-23 | 相邻窗口共用边界 | 边界时刻重复放行 | 按半开区间读取有效窗口 | `src/coverwatch/road_specs/eligibility.py` | `tests/test_road_specs.py::TestEligibility::test_adjacent_windows_are_half_open` |
| TRAP-26 | 两位审核员准备同一版增量 | 迟到签发覆盖新目录 | 发布时比较目录世代 | `src/coverwatch/stock_notices/service.py` | `tests/test_stock_notices.py::TestEdition::test_concurrent_review_cannot_overwrite_newer_generation` |
| TRAP-35 | 准入条件过滤全部候选 | 空候选仍计算相关性或回退旧结果 | 掩码后无结果直接返回原因 | `src/coverwatch/replacement_search/service.py` | `tests/test_service_entry.py::TestBusinessEntry::test_rollback_must_not_resurrect_suspended_result` |
| TRAP-42 | 特征已采集但请求时尚未交付 | 事后看到的读数改变历史顺序 | 同时检查采样与接收时刻 | `src/coverwatch/arrival_feed/history.py` | `tests/test_arrival_feed.py::TestSignal::test_future_and_late_arrival_never_enter_early_decision` |
| TRAP-43 | 可见目录为空或没有相关条目 | 空集上错误打分 | 为全过滤与无召回分别编码 | `src/coverwatch/replacement_search/service.py` | `tests/test_replacement_search.py::TestRecall::test_empty_corpus_and_zero_relevant_terms_are_distinct` |
| TRAP-45 | 混用全角标识、组合重音与符号 | 替换时偏移落在相邻词 | 每个词保留原文位置范围 | `src/coverwatch/cover_aliases/phrases.py` | `tests/test_cover_aliases.py::TestGlossary::test_original_offsets_with_fullwidth_and_combining_mark` |
| TRAP-50 | 两个通道原始分数尺度不同 | 原始分值较大的路线盖过其他候选 | 按名次融合并用固定输入对账 | `src/coverwatch/replacement_search/matching.py` | `tests/test_replacement_search.py::TestRecall::test_reciprocal_rank_resists_raw_score_scale` |
| TRAP-53 | 无关的长查询和当前请求混跑 | 跨请求状态影响当前分数 | 每个查询用自己的词集合与上下文 | `src/coverwatch/replacement_search/service.py` | `tests/test_replacement_search.py::TestRecall::test_prior_query_does_not_change_scores_for_current_request` |
| TRAP-54 | 更新词典、目录或权限后继续使用旧回执 | 新版本仍返回旧候选或旧证据 | 为索引键和回执绑定上游版本 | `src/coverwatch/received_notices/audit.py` | `tests/test_received_notices.py::TestReceipt::test_stale_receipt_rejected_even_on_repeat` |
| TRAP-55 | 错批签发后，后续补报库存沿用错批井框跨度 | 错误规格继续派发，或已核实的代件被一并撤下 | 逐字段裁定：仍带错批值的字段回退到签发前，重新核验的更正保留 | `src/coverwatch/stock_notices/changes.py` | `tests/test_stock_notices.py::TestRetraction` |
| TRAP-56 | 撤回与另一批并发签发同一目录 | 无关货号被撤回拖晚或丢失 | 撤回按 `draft` 寻址，其它批在其 `effective_at` 上重放，被裁定货号以撤回结果为准 | `src/coverwatch/stock_notices/service.py` | `tests/test_stock_notices.py::TestRetraction::test_racing_publication_still_lands_unrelated_rows` |
| TRAP-57 | 同一笔撤回被重复提交 | 重复追加世代、重复恢复 | 以 `draft` 记录一次性结果，重试返回首次结果 | `src/coverwatch/stock_notices/service.py` | `tests/test_stock_notices.py::TestRetraction::test_same_retraction_counts_once_under_concurrency` |

版本、金额和数量均以响应中的来源数据复核。单候选倒排分数与解析式对账，放大一路分数后名次融合结果须保持稳定。
