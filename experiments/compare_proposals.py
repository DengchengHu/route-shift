"""Compare rule and model ordering under a shared budget of simulator checks."""

import argparse
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit

from frontend.backend import TransferProposal, calculate_arrivals, evaluate_plan, transfer_order
from frontend.settings import project_values


ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Candidate:
    move: TransferProposal
    insertion_eta: int
    travel_delta: int
    urgent_delay: int | None


class RankingError(Exception):
    pass


Ranker = Callable[[dict], tuple[list[int], int | None]]


def detour(matrix: dict, previous: str, order: str, following: str | None) -> int:
    extra = matrix[previous][order]
    if following is not None:
        extra += matrix[order][following] - matrix[previous][following]
    return extra


def rule_order(scenario: dict, routes: dict, arrivals: dict, late_orders: tuple[str, ...]) -> list[Candidate]:
    """Rank legal moves without running a trial evaluation for any of them."""
    matrix, orders, couriers = (scenario[key] for key in ("travel_minutes", "orders", "couriers"))
    candidate_moves = []
    on_time_targets = {order: set() for order in late_orders}
    for source, source_route in routes.items():
        for index, order in enumerate(source_route):
            previous = source_route[index - 1] if index else couriers[source]["start"]
            following = source_route[index + 1] if index + 1 < len(source_route) else None
            removed = detour(matrix, previous, order, following)
            for target, target_route in routes.items():
                if source == target or not couriers[target]["accepts_new_order"]:
                    continue
                for index_in_target in range(len(target_route) + 1):
                    if index_in_target:
                        previous = target_route[index_in_target - 1]
                        departure = arrivals[previous] + orders[previous]["service_time"]
                    else:
                        previous, departure = couriers[target]["start"], 0
                    following = target_route[index_in_target] if index_in_target < len(target_route) else None
                    eta = departure + matrix[previous][order]
                    delay = None
                    if order in on_time_targets:
                        delay = max(0, eta - orders[order]["deadline_time"])
                        if not delay:
                            on_time_targets[order].add(target)
                    candidate_moves.append(Candidate(
                        TransferProposal(order, target, index_in_target + 1),
                        eta, detour(matrix, previous, order, following) - removed, delay,
                    ))

    def priority(candidate: Candidate) -> tuple:
        order = candidate.move.order_id
        delay = candidate.urgent_delay
        if delay is None:
            return (2, 0, 0, candidate.travel_delta, order, candidate.move.target_courier, candidate.move.stop_number)
        return (
            0 if delay == 0 else 1, len(on_time_targets[order]), delay, candidate.travel_delta,
            order, candidate.move.target_courier, candidate.move.stop_number,
        )

    return sorted(candidate_moves, key=priority)


def compare_search(scenario: dict, budget: int, shortlist_size: int, rerank: Ranker | None = None) -> dict:
    started = perf_counter()
    initial = {name: courier["route"].copy() for name, courier in scenario["couriers"].items()}
    routes = initial
    evaluation = evaluate_plan(scenario, routes, initial)
    trace = []
    checks = calls = tokens = 0
    token_usage_complete = True
    stop = "budget_exhausted"
    model_error = None

    while evaluation.late_urgent_orders and checks < budget:
        arrivals = calculate_arrivals(scenario, routes)
        pool = rule_order(scenario, routes, arrivals, evaluation.late_urgent_orders)[:shortlist_size]
        if not pool:
            stop = "shortlist_exhausted"
            break
        if rerank is not None:
            pool.sort(key=lambda item: (item.move.order_id, item.move.target_courier, item.move.stop_number))
            context = {
                "routes": routes,
                "urgent_orders": {
                    order: {"eta": arrivals[order], "deadline": data["deadline_time"]}
                    for order, data in scenario["orders"].items()
                    if data.get("urgent", True) and data.get("deadline_time") is not None
                },
                "checks_remaining": budget - checks,
                "candidates": [{"id": index, **asdict(item)} for index, item in enumerate(pool, 1)],
            }
            calls += 1
            try:
                ranking, usage = rerank(context)
                if usage is None:
                    token_usage_complete = False
                else:
                    tokens += usage
                if (not isinstance(ranking, list) or len(ranking) != len(pool)
                        or any(type(index) is not int for index in ranking)
                        or set(ranking) != set(range(1, len(pool) + 1))):
                    raise RankingError("模型排序必须恰好包含每个候选 ID 一次。")
            except RankingError as error:
                model_error = str(error)
                stop = "model_error"
                break
            pool = [pool[index - 1] for index in ranking]

        for item in pool[:budget - checks]:
            move = item.move
            candidate = transfer_order(scenario, routes, move.order_id, move.target_courier, move.stop_number)
            candidate_score = evaluate_plan(scenario, candidate, initial)
            checks += 1
            accepted = candidate_score.rank < evaluation.rank
            trace.append({"check": checks, "move": asdict(move), "rank": candidate_score.rank, "accepted": accepted})
            if accepted:
                routes, evaluation = candidate, candidate_score
                break
        else:
            if checks < budget:
                stop = "shortlist_exhausted"
            break

    if not evaluation.late_urgent_orders:
        stop = "feasible"
    return {
        "strategy": "agent" if rerank else "rule", "feasible": not evaluation.late_urgent_orders,
        "stop": stop, "checks": checks, "model_calls": calls,
        "reported_model_tokens": tokens if token_usage_complete and not model_error else None,
        "elapsed_seconds": round(perf_counter() - started, 4), "rank": evaluation.rank,
        "remaining_late_orders": evaluation.late_urgent_orders, "routes": routes,
        "model_error": model_error, "trace": trace,
    }


def scale_scenario(scenario: dict, copies: int) -> dict:
    """Repeat a fixture in separated zones for a deterministic scaling check."""
    if copies == 1:
        return scenario
    matrix = scenario["travel_minutes"]
    gap = 1 + max(max(row.values()) for row in matrix.values()) + max(
        (order.get("deadline_time") or 0 for order in scenario["orders"].values()), default=0,
    )
    zones = range(1, copies + 1)
    return {
        "couriers": {
            f"{zone}/{key}": {**data, "start": f"{zone}/{data['start']}",
                            "route": [f"{zone}/{order}" for order in data["route"]]}
            for zone in zones for key, data in scenario["couriers"].items()
        },
        "orders": {f"{zone}/{key}": data for zone in zones for key, data in scenario["orders"].items()},
        "travel_minutes": {
            f"{zone}/{source}": {
                f"{other}/{target}": cost if zone == other else gap * abs(zone - other) + cost
                for other in zones for target, cost in row.items()
            }
            for zone in zones for source, row in matrix.items()
        },
    }


def ark_ranker():
    from openai import APIError, OpenAI

    settings = project_values("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL_ID")
    missing = [name for name, value in settings.items() if not value]
    if missing:
        raise ValueError("缺少配置：" + "、".join(missing))
    base = settings["LLM_BASE_URL"].rstrip("/")
    url = urlsplit(base)
    if url.scheme != "https" or not url.hostname or url.path.endswith("/responses"):
        raise ValueError("LLM_BASE_URL 必须是 HTTPS API 基础地址。")
    client = OpenAI(api_key=settings["LLM_API_KEY"], base_url=base, timeout=25, max_retries=0)

    def rerank(context: dict) -> tuple[list[int], int | None]:
        try:
            response = client.responses.create(
                model=settings["LLM_MODEL_ID"],
                input=[
                    {
                        "role": "system",
                        "content": (
                            "你是配送动作排序助手。把给定候选按应当由 Python 优先试算的顺序排列。"
                            "先消除急单超时，留意有些急单只适合少数配送员的首站，"
                            "并考虑插入后可能推迟原路线中的急单，再考虑行程和改派。"
                            "insertion_eta 只表示移入订单自身的到达时间。"
                            '只返回 JSON 对象 {"ranking":[ID,...]}，每个给定 ID 恰好出现一次。'
                        ),
                    },
                    {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
                ],
                text={"format": {"type": "json_object"}}, extra_body={"thinking": {"type": "disabled"}},
                max_output_tokens=512, store=False,
            )
        except APIError as error:
            status = getattr(error, "status_code", None)
            message = f"方舟请求失败（HTTP {status}）。" if status else "方舟连接失败或请求超时。"
            raise RankingError(message) from None
        try:
            ranking = json.loads(response.output_text)["ranking"]
        except (TypeError, KeyError, json.JSONDecodeError):
            raise RankingError("方舟没有返回可解析的候选排序。") from None
        usage = getattr(response.usage, "total_tokens", None)
        return ranking, usage

    return client, rerank


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", type=Path, nargs="+", default=[ROOT / "code_rule/scenarios/first_dispatch.json"])
    parser.add_argument("--copies", type=int, nargs="+", default=[1])
    parser.add_argument("--mode", choices=("rule", "agent", "both"), default="rule")
    parser.add_argument("--budget", type=int, default=24, help="maximum candidate evaluations per run")
    parser.add_argument("--shortlist-size", type=int, default=16)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--json-output", type=Path)
    args = parser.parse_args()
    if min(args.budget, args.shortlist_size, args.repeats, *args.copies) < 1:
        parser.error("budget, shortlist-size, repeats and copies must be positive")

    planned = []
    for path in args.scenario:
        original = json.loads(path.read_text(encoding="utf-8-sig"))
        for copies in args.copies:
            planned.append((path, copies, scale_scenario(original, copies)))

    client = rerank = None
    if args.mode in ("agent", "both"):
        try:
            client, rerank = ark_ranker()
        except (ImportError, ValueError) as error:
            parser.error(str(error))

    results = []
    try:
        for path, copies, scenario in planned:
            for repeat in range(1, args.repeats + 1):
                strategies = [None] if args.mode == "rule" else [rerank] if args.mode == "agent" else [None, rerank]
                for ordering in strategies:
                    result = compare_search(scenario, args.budget, args.shortlist_size, ordering)
                    result.update(scenario=path.name, copies=copies, orders=len(scenario["orders"]), repeat=repeat,
                                  budget=args.budget, shortlist_size=args.shortlist_size)
                    results.append(result)
                    print(json.dumps(
                        {key: value for key, value in result.items() if key not in ("trace", "routes")},
                        ensure_ascii=False,
                    ), flush=True)
    finally:
        if client:
            client.close()
    if args.json_output:
        args.json_output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 1 if any(result["stop"] == "model_error" for result in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
