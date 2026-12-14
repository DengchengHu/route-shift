# RouteShift 前端模型模式

在仓库根目录激活 `route_env`，运行 `python -m frontend`。在窗口右上角选择提案来源。

- **预写建议**重放固定的四条建议，适合对照和复现。
- **豆包 Agent**按时效、路线、稳定性的固定轮询顺序生成建议。每轮把当前配送路线、急单时限、首站 ETA、行程数据和上一轮的校验结果发给方舟。模型返回改派动作和简短理由，Python 试算后决定是否采纳。

模型模式使用仓库根目录 `.env` 的 `LLM_API_KEY`、`LLM_BASE_URL` 和 `LLM_MODEL_ID`，同名环境变量优先。所需依赖为当前 `route_env` 内的 `openai` 和 `python-dotenv`。方舟基础地址示例为 `https://ark.cn-beijing.volces.com/api/v3`。[方舟 Responses API JSON 输出文档](https://docs.volcengine.com/docs/ark/responses-api-structured-output?lang=zh)

当前场景支持把订单改派给另一位配送员，并指定插入站次。格式错误、重复或非法的建议占一轮，当前路线保留。达到全部急单时限时提前停止，连接失败时终止本次运行并显示原因。地图回放展示每轮真正采用的路线，逐轮记录同时保留模型理由与校验结果。

## 前端测试参数

在仓库根目录的 `.env` 中设置，重启界面后生效。同名 PowerShell 环境变量优先。

| 变量 | 默认值 | 用途 |
|---|---|---|
| `ROUTESHIFT_MAX_ROUNDS` | `8` | 轮次下拉框的上限，范围 1–8。更高的硬上限由 `code_rule/coordinator.py` 的 `ROUND_LIMIT` 决定。 |
| `ROUTESHIFT_DEFAULT_ROUNDS` | `4` | 窗口打开时选中的轮次。若高于当前上限，自动选中上限。 |
| `ROUTESHIFT_PROPOSAL_SOURCE` | `scripted` | 默认提案来源，`scripted` 为预写建议，`agent` 为豆包 Agent。 |

预算表示最多执行的轮数。Agent 找到可行方案时提前停止。当前预写场景只有四条建议，选八轮时也最多执行这四条。
