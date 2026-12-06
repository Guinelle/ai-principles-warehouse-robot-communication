# 实验归档

本目录将答辩所需的 CSV、代表性消息账本、图和回放随代码保存。数据来自对应实验输出，文本统一使用 LF 换行，媒体保留原始字节。逐项来源与 SHA-256 见 [manifest.json](manifest.json)。

| 试验 | 快照 |
| --- | --- |
| 四个三车授权注入案例 | [运行汇总](c1-demo/runs.csv)，各案例目录还含清单、动作、发送和接收账本 |
| 50 次三车策略批跑 | [运行汇总](c1-policies/runs.csv) · [配对表](c1-policies/paired.csv) |
| 135 次连续订单批跑 | [运行汇总](c1-fleet/runs.csv) · [108 条配对](c1-fleet/paired.csv) |
| 24 次 C1 申请位置对照 | [原车队分段基线](c1-gate/original-timing.csv) · [泊位运行](c1-gate/bay-runs.csv) · [入口运行](c1-gate/gate-runs.csv) · [分段汇总](c1-gate/stages.csv) · [逐单时间线](c1-gate/crossings.csv) · [12 组配对](c1-gate/paired.csv) |
| E12 阻塞共享 | [运行汇总](e12/runs.csv) · [配对表](e12/paired.csv)，两组另有清单、动作、发送和接收账本 |

## 图和回放

| 可直接打开的材料 | 阅读提示 |
| --- | --- |
| [C1 授权延迟回放](media/c1-comparison.mp4) · [同刻截图](media/c1-comparison.png) | 10.4 秒时，正常组 B 已获授权并向入口合流，延迟组 B 仍在等待 |
| [C1 申请位置和通行效率图](media/c1-gate-summary.png) | 左边比较 150 秒完单数，右边拆开 20 台中负载组的授权保留时长 |
| [E12 信息共享回放](media/e12-comparison.mp4) · [同刻截图](media/e12-comparison.png) | 4.6 秒时，本地探测组 B 正退回分岔口，共享组 B 已走上备用路线 |

从仓库根目录执行 `python scripts/export_evidence.py --check` 可核对已归档文件。完整轨迹、车队逐包收发记录和运行时决策耗时由 [复现命令](../README.md) 在 `outputs/` 生成。重跑时优先用完单数、消息计费和仿真时间核对，墙钟决策耗时随机器与并行负载变化。
