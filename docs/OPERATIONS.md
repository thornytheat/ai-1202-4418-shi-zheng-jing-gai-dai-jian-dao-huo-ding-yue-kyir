# 值班操作

管养仓配员可在终端用 `PYTHONPATH=src python3 -m coverwatch demo --dirty` 复核登记册变更。

1. 查看 `initial` 下的业务结果及其版本。`changes.feed.rejected` 列出应退回的数据行。
2. 使用 `current.binding` 核对新目录、词典、限制和观测世代。`signals.reason` 告知某个建议所用的兜底来源。
3. 使用新的请求编号重试被版本变化拦下的回读。若需要恢复目录内容，先通过 `versions` 取当前世代，再用 `load restore` 提交恢复请求。
4. 错批签发后，通过原签发入口撤回：`load retract` 提交 `{"draft": "错批编号", "effective_at": 生效秒}`。返回值中的 `restored` 为恢复的货号、`withdrawn` 为移出的货号、`corrections` 为更正后仍生效的货号；重复提交同一笔撤回只生效一次。撤回后下一次订阅即使用纠正后的目录。

`sample_data/working_register.json` 是值班开始时的登记。`sample_data/operational_changes.json` 给出来源重发、冲突条目、过期时段及迟到的观测。运行目录 `state/` 存放 SQLite 持久化数据。启用多进程查询时只共享数据库卷，避免运行中复制 WAL 文件。
