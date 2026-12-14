# 出餐延误与动态改派

## 事故交接 Agent

`incident_agent.py` 负责把骑手上报整理成可校验的交接草案。每轮 Agent 只能提交一个动作。

| 动作 | 职责 |
|---|---|
| `lookup` | 查询上报骑手当前位置、已取订单和时限，或查询待命骑手的位置。工具由 Python 按当前场景时刻执行。 |
| `clarify` | 确认事故类型、订单身份或餐品是否可交接。演示场景的确认记录在发出相应问题后才进入 Agent 的上下文。 |
| `submit` | 提交事故类型和订单 ID。Python 用发布时的位置和订单时限试算，选出可按时送达的接手骑手后发布仿真指令。 |

`handoff.py` 从米制坐标和固定速度计算位置与时刻。第一版候选为没有未完成订单的待命骑手。急单在收到与指令匹配的交接回执前保持原骑手归属。JSON 时间轴记录上报、查询、澄清、发布和生效，`agent_elapsed_ms` 单独记录 Agent 各轮决策的实际耗时。

豆包模式会向项目配置的方舟 API 发送当前上报和已查询、已确认的状态。模型返回查询、追问或草案，Python 在本地执行查询和校验。交接指令通过校验后，`dispatch_messages.py` 用固定模板生成两条消息，分别进入原骑手和接手骑手的仿真收件箱。消息包含急单、交接坐标和预计时刻；订单归属在收到交接回执后更新。真实短信、推送或接单端需要另接消息渠道。

从项目根目录运行。地图回放依赖 `requirements-ui.txt`，默认用确定性策略走完同一流程。使用 `--mode model` 前安装 `openai`，并配置项目 `.env` 中的豆包接口。模型接收当前上报和已经查询或确认的状态。

```powershell
conda activate ./route_env
python -m code_local.incident_agent
python -m code_local.incident_agent --mode model --output "$env:TEMP\routeshift-handoff.json"
python -m code_local.incident_agent --await-confirmation
python -m code_local.incident_agent --await-receipt
python -m unittest code_local.test_dynamic code_local.test_incident_agent -v
```

`scenarios/accident_handoff.json` 的地图为 500 × 500 米，骑手速度统一为 6 米/秒。小李第 90 秒停驶，第 95 秒上报。确认可交接后在第 110 秒发布指令，小王第 125 秒到现场，第 135 秒完成交接，急单预计第 170 秒送达，截止时间是第 175 秒。场景中的上报、人工确认和接手回执是可复跑的样例数据。

### 地图回放与仿真收件箱

在 500 × 500 米坐标格里播放骑手轨迹。可拖动时间滑块、点击时间轴事件或选择地图上的骑手与送达点。仿真收件箱在指令发布时出现通知，地图上的订单归属在交接生效后才切换。

第三个页签「请求体接收与发布模拟」按场景时间展示骑手上报、Agent 请求与响应、本地查询、追问与确认、路线试算、交接指令、仿真投递和回执。选中一条记录可以复制它的业务 JSON。Agent 响应记录另外显示实际耗时，方舟模式的记录包含模型名与实际提交的业务输入。新报告的 `communication` 字段保存完整的业务通信记录；旧报告按留存的时间轴显示上报、查询、指令和消息等记录。

内置回放默认使用采样种子 `12`，点击「重新采样」可生成一组新位置。待命骑手在地图边界内、距事故点直线距离 500 米以内随机采样整米坐标；发生事故的小李保持原路线和停驶点。每次都由 Python 重新计算接手人、交接时间和急单到达时间。满足时限才生成指令和仿真通知，采样场景的回执时间随接手路线更新。使用 `--seed` 可复现同一组位置，`--fixed` 可回放原固定样例，`--report` 使用报告中已记录的位置。

```powershell
python -m code_local.incident_replay
python -m code_local.incident_replay --seed 9
python -m code_local.incident_replay --fixed
python -m code_local.incident_agent --seed 9 --output "$env:TEMP\routeshift-handoff.json"
python -m code_local.incident_replay --report "$env:TEMP\routeshift-handoff.json"
```

## 出餐延误回放

从项目根目录运行。默认用规则试算，Qt 回放可以直接打开，也可以读取对照报告。

```powershell
conda activate ./route_env
python -m code_local.compare --budget 4
python -m code_local.replay
```

使用根目录 `.env` 中的 `LLM_API_KEY`、`LLM_BASE_URL` 和 `LLM_MODEL_ID` 运行真实对照。`both` 会把合成场景和候选发给模型，并记录实际请求次数、耗时和可用的 token 统计。输出文件也包含每轮候选的试算结果，可在回放里切换查看两种策略。

```powershell
python -m code_local.compare --mode both --budget 4 --output "$env:TEMP\routeshift-delay.json"
python -m code_local.replay --report "$env:TEMP\routeshift-delay.json"
```

## 演示场景

第 8 分钟，A 单的预计出餐时间由第 9 分钟改到第 19 分钟。小李已经送完 C，小王已经取到 B，U 是小李路线里的后续急单。延误前 U 预计第 18 分钟送达，延误后沿原路线要到第 28 分钟，超过 22 分钟的截止时间。把 U 改到小王的第 2 单后，B 仍在第 9 分钟送达，U 在第 17 分钟送达。

从事件时刻的骑手位置重算。每个未取餐订单依次取餐和送达，取、送各占用 1 分钟，到达收货点的时刻用于判定超时。地图采用格点和曼哈顿行程时间。已完成的订单保存在事件快照中，已取餐订单固定归属。当前候选支持将一笔未取餐订单移动到其他骑手的剩余路线。

规则和豆包共用候选生成和试算预算。规则优先看急单超时和移入路线的新增行程，豆包可以重新调整同一批候选的排序。完整计算一次候选方案计入一次试算，采纳计划后使用新状态继续搜索。共同的目标为急单均按时，超时分钟、改派数和行程等由 Python 统一评估。这个样例用于验证闭环，策略优劣需要在独立场景中进一步比较。

## 两笔急单竞争首站

第 8 分钟收到 A 单的出餐延误后，小李继续负责已锁定的 A，且暂时不接新改派。沿原路线，U、V 分别预计第 25、33 分钟送达，截止时间分别是第 15、22 分钟。小王可以单独让任一单按时，但同送两单时无论谁在前，都至少有一单超时。小赵能及时送 V，赶不上 U 的时限。

在 4 次完整试算内，规则贪心先用小王解决就近的 V，最终 U 还是晚 3 分钟。两步搜索从规则排序的前两条候选分别展开一层，允许保留暂时没有达到目标的分支。它试到 V 给小赵、U 给小王的组合，两单分别在第 14、15 分钟送达。回放中的「探索分支」表示试算轨迹，「入选最终路径」显示最终方案由哪两步组成。

```powershell
# 离线用同等试算次数比较两种规则策略
python -m code_local.compare --conflict --budget 4
python -m code_local.replay --conflict

# 用同等试算次数加测豆包，再用同等墙钟时限比较
python -m code_local.compare --conflict --mode both --budget 4 --output "$env:TEMP\routeshift-conflict.json"
python -m code_local.compare --conflict --mode both --budget 8 --time-limit-ms 500 --output "$env:TEMP\routeshift-conflict-500ms.json"
python -m code_local.replay --report "$env:TEMP\routeshift-conflict.json"
```

墙钟实验从策略开始排序时计时，包含模型请求与完整试算时间。达到时限时停止提交新试算，超时回来的结果不会采纳。报告记录实际耗时，网络请求取消和收尾可能使耗时略超上限。每组最多 8 次完整试算仍是共同上限。三组使用相同的候选生成和路线校验，豆包改变单步候选顺序，两步搜索额外比较两条前缀的后续动作。该样例用于区分排序收益、搜索收益和响应成本。

```powershell
python -m unittest code_local.test_dynamic -v
```
