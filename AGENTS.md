# 仓储多机器人项目导读

供第一次接手本仓库的代码 Agent 阅读。先确认当前提交，再读 [组员导读](docs/TEAM_HANDOFF.md)、[运行说明](README.md)、[实验报告](RESULTS.md)和[证据索引](evidence/README.md)。这些材料自包含，可以直接用于向组员介绍项目。

## 建立项目模型

- C1 是单车窄通道。车辆根据局部位姿、邻近检测与收件箱行动。资源 Agent 根据收到的请求发唯一有效授权；车辆完全驶出才释放。物理评估器可读全局状态用于检查，车辆决策通过受限观测接口。
- F 在待申请阶段每决策步全域广播，P 在邻域周期广播，E 在邻域事件广播，U 保留 E 的触发规则并定向发给 C1。四组共用编码、控制器和授权释放协议。一次广播按一次发送计费，无关消息按实际接收条目计数。
- 车队基线覆盖 3、8、12、20 台和连续订单。入口申请对照固定 E 策略，在相同路线上的泊位与入口等待位之间改变申请点。该对照两组共用额外的制动余量和入口车道让行规则。
- E12 是独立的两车阻塞场景。A 局部探测后发布消息，B 在分岔口决定是否提前绕行。对照固定起点、订单、障碍和备用路线。

## 源码入口

| 任务 | 先读 |
| --- | --- |
| 命令、统一步进、原始日志 | [cli.py](src/warehouse_sim/cli.py)、[runner.py](src/warehouse_sim/runner.py) |
| 车辆状态与排队授权 | [agent.py](src/warehouse_sim/agent.py)、[resource.py](src/warehouse_sim/resource.py)、[messages.py](src/warehouse_sim/messages.py) |
| 丢包、时延、计费与物理安全评估 | [comm.py](src/warehouse_sim/comm.py)、[backend_mujoco.py](src/warehouse_sim/backend_mujoco.py) |
| 连续订单与入口申请对照 | [fleet.py](src/warehouse_sim/fleet.py)、[timing.py](src/warehouse_sim/timing.py)、[c1_gate_study.json](configs/c1_gate_study.json) |
| E12 与回放 | [blockage.py](src/warehouse_sim/blockage.py)、[replay.py](src/warehouse_sim/replay.py) |

## 从证据回答问题

- 四个 C1 授权注入案例用 [演示汇总](evidence/c1-demo/runs.csv) 和每个案例的 `actions.csv`、`packets.csv`、`deliveries.csv` 核对。物理入道时刻用汇总里的 `b_enter_s`，动作日志用决策步，精度不同。
- 50 次三车策略批跑与 135 次连续订单批跑是两批不同的运行，分别看 [三车策略汇总](evidence/c1-policies/runs.csv) 和 [车队汇总](evidence/c1-fleet/runs.csv)。复核策略差值时按 `case_id`、`seed`、策略和广播周期筛选。
- 入口申请为 24 次、12 组配对。用 [分段汇总](evidence/c1-gate/stages.csv)核对保留、入道和实际占道时长，用[配对表](evidence/c1-gate/paired.csv)核对完单差值，用[逐单时间线](evidence/c1-gate/crossings.csv)核对阶段定义。分段均值只取观测到释放抵达的记录，积压是已发布但未完成的订单数。
- E12 对照用 [运行汇总](evidence/e12/runs.csv)和[差值](evidence/e12/paired.csv)。比特是模拟的应用层序列化负载与固定头部，碰撞、吞吐和送达时间基于给定场景。报告暂无实车或实际无线链路测量。
- 版本说明应注明实际读取的 Git 提交、相关配置、统计口径和证据路径。复跑会重新写入 `outputs/`；只读核对可以先执行 `python scripts/export_evidence.py --check`，无需生成全部账本。验证实现的入口是 `uv run --locked python -m unittest discover -s tests -v`。

交接时按项目目标、运行入口、关键对照和适用范围说明。图中缺少的细节以原始表格和运行清单为准。
