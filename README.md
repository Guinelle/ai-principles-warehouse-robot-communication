# 仓储多机器人轻量化通信仿真

人工智能原理课程项目。场景 C1 是一条只能单车通过的仓储窄通道。三车演示中，A、B 通过申请和释放消息交接通行权，C 在旁路运输，用于观察无关广播。连续订单实验把 C1 扩展到 3、8、12 和 20 台车。独立的 E12 场景比较局部探测与阻塞消息共享下的绕行。

**组员先读[交接导读](docs/TEAM_HANDOFF.md)。** 给代码 Agent 的入口是 [AGENTS.md](AGENTS.md)。[证据目录](evidence/README.md)提供可直接读取的 CSV、答辩图和两段回放，无需先跑仿真。

## 运行

在本目录执行。环境使用 Python 3.12 和 MuJoCo 3.6.0，`uv.lock` 锁定完整依赖。

```powershell
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
uv run --locked warehouse-sim demo
uv run --locked warehouse-sim batch
uv run --locked warehouse-sim render
```

`demo` 生成正常、B 授权延迟 2 秒、B 首条授权丢失和 B 授权持续屏蔽四个案例。`batch` 对两个网络条件、五个随机种子和五个策略配置各跑一遍。`render` 默认将 C1 正常组和授权延迟组的同刻轨迹渲染为并排 MP4 和截图，需要可用的 OpenGL。

也可以实时打开 MuJoCo 查看器。手动关闭会在账本中留下实际运行时长。

```powershell
uv run --locked warehouse-sim run --case hold-b --policy E --viewer --out outputs/live
```

运行连续订单批跑与 E12 对照。

```powershell
uv run --locked warehouse-sim fleet --workers 4
uv run --locked warehouse-sim timing --runs outputs/fleet --case n03-mid --case n08-mid --case n12-mid --case n20-mid --case n20-stress --out outputs/timing-baseline
uv run --locked warehouse-sim e12
uv run --locked warehouse-sim render --left outputs/e12/local-only --right outputs/e12/shared --out outputs/e12/e12-comparison.mp4
```

`fleet` 默认运行 135 次。只复核一个配置时，用 `--case n20-stress --policy U --seed 11 --out outputs/fleet-check`。加 `--trace` 可保存车队逐步轨迹。完整车队账本约 410 MB。

## C1 申请位置对照

复核从泊位申请和从入口申请的配对实验，两组都使用事件广播 E。

```powershell
uv run --locked warehouse-sim fleet --config configs/c1_gate_study.json --policy E --workers 3 --request-point bay --out outputs/gate-study/bay
uv run --locked warehouse-sim fleet --config configs/c1_gate_study.json --policy E --workers 3 --request-point gate --out outputs/gate-study/gate
uv run --locked warehouse-sim timing --runs outputs/gate-study/bay --runs outputs/gate-study/gate --out outputs/gate-study/timing
```

`timing` 从订单、发送和接收账本复算各阶段时长，并校验配对运行的订单、完整路线和控制参数一致。产物包括逐单 `crossings.csv`、分组 `stages.csv` 和逐种子 `paired.csv`。分段平均值统计已完整观测到释放抵达管理方的交接。期末未完成的订单仍计入积压。

需要重画答辩图时，可用 `uv run --locked --with matplotlib python scripts/plot_gate_study.py`。完成所有上游实验、回放和制图后，用 `python scripts/export_evidence.py` 刷新随仓库保存的证据快照。

## 源文件和输出

| 位置 | 用途 |
| --- | --- |
| [assets/warehouse.xml](assets/warehouse.xml) | C1、货架、等待位、旁路和三台车辆的 MJCF |
| [configs/c1_demo.json](configs/c1_demo.json) | 路线、订单启动、链路、发送周期和种子 |
| [configs/c1_fleet.json](configs/c1_fleet.json) | 连续订单、3–20 台车、负载和链路实验矩阵 |
| [configs/c1_gate_study.json](configs/c1_gate_study.json) | C1 泊位和入口申请对照的工况与共同制动参数 |
| [configs/e12_demo.json](configs/e12_demo.json) | E12 障碍、探测范围、消息时效和绕行路线 |
| [src/warehouse_sim](src/warehouse_sim/) | 车辆 Agent、资源协议、模拟链路、MuJoCo 控制、实验和回放 |
| [tests](tests/) | 协议、消息计费和真实 MuJoCo 原型的回归测试 |
| [实测结果](RESULTS.md) | 交接时间线、规模实验、E12 对照和数据口径 |
| [公开证据归档](evidence/README.md) | 可直接核对的快照、代表性账本、图和回放 |
| `outputs/demo/` | 因果对照的轨迹、原始日志和并排视频 |
| `outputs/batch/` | 50 次运行的明细目录、`runs.csv` 和 `paired.csv` |
| `outputs/fleet/` | 135 次连续订单运行、逐单账本、汇总和配对差值 |
| `outputs/gate-study/` | 24 次申请位置对照，以及订单分段时长和 12 组配对汇总 |
| `outputs/e12/` | 共享开关对照、消息日志和并排回放 |

每次运行都写出 `manifest.json`、`packets.csv`、`deliveries.csv`、`actions.csv`、`runs.csv`。C1 另记 `orders.csv`，包含已释放但仍在排队的订单。单次运行与演示组默认另存 `trajectory.csv`。生成的输出和虚拟环境由 Git 忽略。用 `uv run --locked python scripts/export_evidence.py --check` 可核对仓库随附的快照。

## 协议与计费

- C1 管理 Agent 仅处理收到的车辆请求和释放消息。队列按到达决策步排序，同步到达按车辆编号排序。重复申请复用同一授权，重复释放可重发确认，超时保持已有占用。
- 车辆只使用自己的位姿、局部邻近检测和收件箱。底盘采用平面双向速度执行器与固定航点。评估器每 0.01 秒检查车体是否重叠占用 C1、是否发生车车或车货架接触、进入时是否持有当前授权。Agent 每 0.1 秒决策一次。
- F 每决策步全域广播待申请状态，P 按周期在邻域广播，E 用事件触发的邻域广播，U 用相同触发规则定向给已知 C1 管理端点。各组的授权、释放和释放确认规则相同。
- 模拟链路每次发送按 UTF-8 JSON 字节数加 8 字节固定头部计费。广播计一次发送，每个接收或丢包单列记录。模型使用静态已知的 C1 地址，模拟收端重复交付并计入接收数。发送者重发是新的计费发送。
- 车队实验预生成订单到达序列，按车辆轮流预先指派。同一辆车完成取送、收到释放确认后，才开始下一笔已发布订单，并为新一趟生成新的申请号。车库来回程走分开的车道。C1 授权从等待泊位起保护合流与通行，车体完全驶出 C1 后释放。
- E12 的 A 仅在本地探测到阻塞时发布一条带观测时刻的消息。B 仍可从本地探测绕行。收到有效消息时可在分岔口直接改道。
