# 候选排序对照实验

规则用急单时限、可按时插入的配送员数量和行程变化筛出同一批候选。规则组直接按这套规则顺序试算，Agent 组用方舟模型给这批候选重新排序。两组都使用现有配送试算器，按顺序检查候选并采纳第一个能改善评分的动作。每次采纳都会更新状态和候选。

在仓库根目录运行。先启用 `route_env`。

```powershell
conda activate .\route_env
python -m experiments.compare_proposals --scenario code_rule/scenarios/RouteShift-two-urgent-orders.json --copies 1 4 --budget 24 --shortlist-size 16
```

默认运行纯规则组，`--copies 1 4` 分别测试原始六单和分区复制的 24 单。扩大版保留各区内部的行程时间，各区之间的行程时间加长。可以用 `--scenario` 传入一份或多份独立场景。

用下面的命令跑对照。Agent 从项目 `.env` 或同名环境变量读取已有的 `LLM_API_KEY`、`LLM_BASE_URL` 和 `LLM_MODEL_ID`。模型每次只为当前候选池排序。

```powershell
python -m experiments.compare_proposals --scenario code_rule/scenarios/RouteShift-two-urgent-orders.json --copies 1 4 --mode both --budget 24 --shortlist-size 16 --json-output ranking-results.json
```

`--budget` 是每组正式试算候选的上限。两组各计算一次初始评分，筛选候选时使用当前路线的 ETA 和局部行程数据，初始评分与这些筛选计算均计入耗时。达到可行方案时提前结束；候选池用完时记录当前最好方案。Agent 排序报错时，结果记录失败原因和实际模型调用次数。

每行输出包括是否可行、实际试算次数、模型调用次数、可用的 token 用量和总耗时。评分 `rank` 依次记录急单超时数、急单超时分钟、普通订单超时分钟、改派数和总行程分钟。指定 `--json-output` 后还会保存最终路线和逐次试算记录。使用 `--repeats` 可以重复运行同一组参数。
