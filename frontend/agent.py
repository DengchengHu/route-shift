"""将方舟模型的改派建议接到 RouteShift 的配送校验器。"""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

from .backend import (
    ROLES, ROUND_LIMIT, PlanEvaluation, PlanSnapshot, TransferProposal,
    calculate_arrivals, evaluate_plan, explain_change, transfer_order,
)
from .settings import project_values


ROLE_FOCUS = {
    "时效": "优先减少超时急单数，其次减少急单超时分钟。",
    "路线": "优先减少绕行，挑选合适的配送员和插入站次，同时避免急单超时。",
    "稳定性": "优先保留原来的派单，减少已改派的订单，同时避免急单超时。",
}


class AgentError(Exception):
    """模型配置或连接失败，错误可在界面展示。"""


class InvalidProposal(ValueError):
    """模型本轮没有给出有效格式的建议。"""


@dataclass(frozen=True)
class Suggestion:
    proposal: TransferProposal
    explanation: str


@dataclass(frozen=True)
class AgentRound:
    role: str
    proposal: TransferProposal | None
    accepted: bool
    reason: str
    explanation: str = ""


@dataclass(frozen=True)
class AgentRunResult:
    routes: dict[str, list[str]]
    evaluation: PlanEvaluation
    rounds: tuple[AgentRound, ...]
    stop_reason: str
    snapshots: tuple[PlanSnapshot, ...]


def parse_suggestion(output: str) -> Suggestion:
    try:
        data = json.loads(output)
    except (TypeError, json.JSONDecodeError):
        raise InvalidProposal("模型返回的内容无法解析为 JSON。") from None
    if not isinstance(data, dict) or data.keys() != {"order_id", "target_courier", "stop_number", "reason"}:
        raise InvalidProposal("模型建议需要包含订单、目标配送员、站次和理由。")
    if any(not isinstance(data[key], str) or not data[key].strip() for key in ("order_id", "target_courier", "reason")):
        raise InvalidProposal("订单、配送员和理由必须是非空字符串。")
    stop_number = data["stop_number"]
    if type(stop_number) is not int or stop_number < 1:
        raise InvalidProposal("模型建议的站次必须是从 1 开始的整数。")
    return Suggestion(
        TransferProposal(data["order_id"].strip(), data["target_courier"].strip(), stop_number),
        " ".join(data["reason"].split())[:120],
    )


def run_agent_rotation(
    scenario: dict,
    propose: Callable[[str, dict], Suggestion],
    *,
    max_rounds: int,
    on_progress: Callable[[int, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> AgentRunResult:
    if not 1 <= max_rounds <= ROUND_LIMIT:
        raise ValueError(f"轮次预算必须在 1 至 {ROUND_LIMIT} 之间。")

    initial_routes = {name: courier["route"].copy() for name, courier in scenario["couriers"].items()}
    routes = initial_routes
    evaluation = evaluate_plan(scenario, routes, initial_routes)

    def snapshot() -> PlanSnapshot:
        return PlanSnapshot({name: route.copy() for name, route in routes.items()}, evaluation)

    snapshots = [snapshot()]
    rounds = []
    attempted = set()
    stop_reason = "用完模型调用预算"

    for index in range(max_rounds):
        if not evaluation.late_urgent_orders:
            break
        if cancelled and cancelled():
            stop_reason = "已取消"
            break
        role = ROLES[index % len(ROLES)]
        if on_progress:
            on_progress(index + 1, role)
        first_stop_eta = {}
        for order_id in evaluation.late_urgent_orders:
            first_stop_eta[order_id] = {
                name: scenario["travel_minutes"][courier["start"]][order_id]
                for name, courier in scenario["couriers"].items()
                if courier["accepts_new_order"] and order_id not in routes[name]
            }
        state = {
            "couriers": scenario["couriers"],
            "orders": scenario["orders"],
            "travel_minutes": scenario["travel_minutes"],
            "initial_routes": initial_routes,
            "current_routes": routes,
            "arrivals": calculate_arrivals(scenario, routes),
            "late_urgent_orders": evaluation.late_urgent_orders,
            "eta_if_first_stop": first_stop_eta,
            "previous_round": asdict(rounds[-1]) if rounds else None,
        }

        proposal = None
        explanation = ""
        accepted = False
        try:
            suggestion = propose(role, state)
            proposal, explanation = suggestion.proposal, suggestion.explanation
            if proposal in attempted:
                raise ValueError("当前路线下已试算过这条建议。")
            attempted.add(proposal)
            candidate_routes = transfer_order(
                scenario, routes, proposal.order_id, proposal.target_courier, proposal.stop_number
            )
            candidate = evaluate_plan(scenario, candidate_routes, initial_routes)
            reason = explain_change(evaluation, candidate)
            accepted = candidate.rank < evaluation.rank
            if accepted:
                routes, evaluation = candidate_routes, candidate
                attempted.clear()
        except AgentError as error:
            rounds.append(AgentRound(role, None, False, str(error)))
            snapshots.append(snapshots[-1])
            stop_reason = "模型请求失败"
            break
        except ValueError as error:
            reason = str(error)

        rounds.append(AgentRound(role, proposal, accepted, reason, explanation))
        snapshots.append(snapshot() if accepted else snapshots[-1])

    if not evaluation.late_urgent_orders:
        stop_reason = "达到目标"
    return AgentRunResult(routes, evaluation, tuple(rounds), stop_reason, tuple(snapshots))


def run_ark_rotation(
    scenario: dict,
    *,
    max_rounds: int,
    on_progress: Callable[[int, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> AgentRunResult:
    try:
        from openai import APIError, OpenAI
    except ImportError:
        raise AgentError("模型模式需要安装 openai。") from None

    keys = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL_ID")
    values = project_values(*keys)
    missing = [key for key, value in values.items() if not value]
    if missing:
        raise AgentError("请在项目 .env 中配置 " + "、".join(missing))
    base_url = values["LLM_BASE_URL"].rstrip("/")
    url = urlsplit(base_url)
    if url.scheme != "https" or not url.hostname or url.path.endswith("/responses"):
        raise AgentError("LLM_BASE_URL 应是 HTTPS API 基础地址，例如方舟的 /api/v3。")

    with OpenAI(api_key=values["LLM_API_KEY"], base_url=base_url, timeout=25.0, max_retries=0) as client:
        def propose(role: str, state: dict) -> Suggestion:
            instructions = (
                f"你是配送调度的{role}专家。{ROLE_FOCUS[role]}"
                "根据当前路线、服务时间、行程时间和上一轮结果提出一条跨配送员改派。"
                "只能移动现有订单，不能发给不能接新单的配送员。"
                "站次从 1 开始。放第 1 站才从配送员起点直达该单，"
                "放到第 2 站或更晚必须加上之前各站的行程和服务时长。"
                "eta_if_first_stop 列出了超时急单放到另一位可接单配送员第 1 站的到达时间。"
                "如果理由使用了这项到达时间，stop_number 必须是 1。"
                "优先解决当前急单超时，再考虑行程和改派数。"
                "只返回一个 JSON 对象，包含 order_id、target_courier、stop_number、reason。"
                "订单和配送员使用数据里的 ID，stop_number 用整数，reason 用一句简短中文。"
            )
            try:
                response = client.responses.create(
                    model=values["LLM_MODEL_ID"],
                    input=[
                        {"role": "system", "content": instructions},
                        {"role": "user", "content": json.dumps(state, ensure_ascii=False)},
                    ],
                    text={"format": {"type": "json_object"}},
                    extra_body={"thinking": {"type": "disabled"}},
                    max_output_tokens=512,
                    store=False,
                )
            except APIError as error:
                http_status = getattr(error, "status_code", None)
                message = f"方舟请求失败（HTTP {http_status}）。" if http_status else "连接方舟失败或请求超时。"
                raise AgentError(message) from None
            if response.status != "completed":
                raise InvalidProposal("方舟没有返回完整的模型建议。")
            return parse_suggestion(response.output_text)

        return run_agent_rotation(
            scenario, propose, max_rounds=max_rounds, on_progress=on_progress, cancelled=cancelled,
        )
