# 仓储多机器人轻量化通信仿真

人工智能原理课程项目。场景 C1 是一条只能单车通过的仓储窄通道。A、B 从两端接近，由 C1 资源 Agent 根据请求和实际驶出后的释放消息交接通行权。C 在旁路完成独立订单，用于观察无关广播的接收开销。

## 运行

在本目录执行。环境使用 Python 3.12 和 MuJoCo 3.6.0，`uv.lock` 锁定完整依赖。

```powershell
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
uv run --locked warehouse-sim demo
uv run --locked warehouse-sim batch
uv run --locked warehouse-sim render
```

`demo` 生成正常、B 授权延迟 2 秒、B 首条授权丢失和 B 授权持续屏蔽四个案例。`batch` 对两个网络条件、五个随机种子和五个策略配置各跑一遍。`render` 根据前两组记录的同一仿真时间渲染并排 MP4 和一帧截图，需要可用的 OpenGL。

也可以实时打开 MuJoCo 查看器。手动关闭会在账本中留下实际运行时长。

```powershell
uv run --locked warehouse-sim run --case hold-b --policy E --viewer --out outputs/live
```

## 源文件和输出

| 位置 | 用途 |
| --- | --- |
| [assets/warehouse.xml](assets/warehouse.xml) | C1、货架、等待位、旁路和三台车辆的 MJCF |
| [configs/c1_demo.json](configs/c1_demo.json) | 路线、订单启动、链路、发送周期和种子 |
| [src/warehouse_sim](src/warehouse_sim/) | 车辆 Agent、资源协议、模拟链路、MuJoCo 控制、实验和回放 |
| [tests](tests/) | 协议、消息计费和真实 MuJoCo 原型的回归测试 |
| [首轮实测结果](RESULTS.md) | 交接时间线、策略数据和结论的适用范围 |
| `outputs/demo/` | 因果对照的轨迹、原始日志和并排视频 |
| `outputs/batch/` | 50 次运行的明细目录、`runs.csv` 和 `paired.csv` |

每次运行都写出 `manifest.json`、`packets.csv`、`deliveries.csv`、`actions.csv`、`runs.csv`。单次运行与演示组另存 `trajectory.csv`。生成的输出和虚拟环境由 Git 忽略。

## 协议与计费

- C1 管理 Agent 仅处理收到的车辆请求和释放消息。队列按到达决策步排序，同步到达按车辆编号排序。重复申请复用同一授权，重复释放可重发确认，超时保持已有占用。
- 车辆只使用自己的位姿、局部邻近检测和收件箱。底盘采用平面双向速度执行器与固定航点。评估器每 0.01 秒检查车体是否重叠占用 C1、是否发生车车或车货架接触、进入时是否持有当前授权。Agent 每 0.1 秒决策一次。
- F 每决策步全域广播待申请状态，P 按周期在邻域广播，E 用事件触发的邻域广播，U 用相同触发规则定向给已知 C1 管理端点。各组的授权、释放和释放确认规则相同。
- 模拟链路每次发送按 UTF-8 JSON 字节数加 8 字节固定头部计费。广播计一次发送，每个接收或丢包单列记录。模型使用静态已知的 C1 地址，模拟收端重复交付并计入接收数。发送者重发是新的计费发送。
