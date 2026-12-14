"""在同一出餐延误场景下对照规则排序和豆包重排。"""

import argparse
import json
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from .ark import open_ark_client
from .simulator import DEMO, Move, Plan, apply_delay, distance, evaluate, load_scenario, original_routes, trial


Ranker = Callable[[dict], tuple[list[int], int | None]]
CONFLICT = DEMO.with_name("competing_urgent_orders.json")
TIME_LIMIT = "达到耗时上限"


class RankingError(Exception):
    """单次模型请求或排名校验失败。"""


def rule_candidates(scene: dict, plan: Plan) -> list[dict]:
    orders = scene["orders"]
    late = plan.evaluation.late_urgent_orders
    candidates = []
    for source, route in sorted(plan.routes.items()):
        for order_id in route:
            order = orders[order_id]
            if order.get("picked_by") or order.get("fixed_courier"):
                continue
            pickup, dropoff = order["pickup"], order["dropoff"]
            for target, target_route in sorted(plan.routes.items()):
                courier = scene["couriers"][target]
                if target == source or not courier["accepts_new_order"]:
                    continue
                for index in range(len(target_route) + 1):
                    previous = orders[target_route[index - 1]]["dropoff"] if index else courier["start"]
                    detour = distance(scene, previous, pickup) + distance(scene, pickup, dropoff)
                    if index < len(target_route):
                        following = orders[target_route[index]]
                        next_stop = following.get("pickup", following["dropoff"])
                        detour += distance(scene, dropoff, next_stop) - distance(scene, previous, next_stop)
                    candidates.append({
                        "id": len(candidates) + 1,
                        "move": asdict(Move(order_id, target, index + 1)),
                        "target_detour_minutes": detour,
                    })
    return sorted(candidates, key=lambda item: (
        item["move"]["order_id"] not in late, item["target_detour_minutes"], item["id"],
    ))


def run_search(
    scene: dict, initial: Plan, budget: int, ranker: Ranker | None = None, *, time_limit_ms: int | None = None,
) -> dict:
    start = perf_counter()
    deadline = start + time_limit_ms / 1000 if time_limit_ms is not None else float("inf")
    current = initial
    rounds = []
    calls = 0
    token_counts = []
    stop_reason = "用完试算预算"
    while not current.goal_met and len(rounds) < budget:
        if perf_counter() >= deadline:
            stop_reason = TIME_LIMIT
            break
        candidates = rule_candidates(scene, current)
        if not candidates:
            stop_reason = "没有可改派候选"
            break
        if ranker is not None:
            remaining = deadline - perf_counter()
            if remaining <= 0:
                stop_reason = TIME_LIMIT
                break
            calls += 1
            try:
                context = {"scene": scene, "current": asdict(current), "candidates": candidates}
                if time_limit_ms is not None:
                    context["available_seconds"] = remaining
                ids, usage = ranker(context)
                token_counts.append(usage)
                expected = {item["id"]: item for item in candidates}
                if (
                    not isinstance(ids, list) or len(ids) != len(expected)
                    or any(type(item) is not int for item in ids) or set(ids) != expected.keys()
                ):
                    raise RankingError("模型排名必须恰好列出每个候选 ID 一次。")
                candidates = [expected[item] for item in ids]
            except RankingError as error:
                stop_reason = TIME_LIMIT if perf_counter() >= deadline else f"模型重排失败。{error}"
                break

        for item in candidates[:budget - len(rounds)]:
            if perf_counter() >= deadline:
                stop_reason = TIME_LIMIT
                break
            result = trial(scene, current.routes, Move(**item["move"]))
            expired = perf_counter() >= deadline
            accepted = not expired and result.evaluation.rank < current.evaluation.rank
            rounds.append({
                "move": item["move"], "accepted": accepted,
                "previous_rank": current.evaluation.rank, "trial": asdict(result),
                "expired": expired,
            })
            if expired:
                stop_reason = TIME_LIMIT
                break
            if accepted:
                current = result
                break
        else:
            if len(rounds) < budget:
                stop_reason = "当前候选全部试算完毕"
            break
        if stop_reason == TIME_LIMIT:
            break

    if current.goal_met:
        stop_reason = "急单均按时"
    return {
        "goal_met": current.goal_met, "stop_reason": stop_reason,
        "trial_count": len(rounds), "model_calls": calls,
        "model_tokens": sum(token_counts) if len(token_counts) == calls and None not in token_counts else None,
        "elapsed_ms": round(1000 * (perf_counter() - start), 2),
        "final": asdict(current), "rounds": rounds,
    }


def run_lookahead(scene: dict, initial: Plan, budget: int, *, time_limit_ms: int | None = None) -> dict:
    """试算规则排序前两条首步，轮流向前展开一层。"""
    start = perf_counter()
    deadline = start + time_limit_ms / 1000 if time_limit_ms is not None else float("inf")
    rounds = []
    best = initial
    selected = None
    stop_reason = "当前候选全部试算完毕"
    if not initial.goal_met:
        frontier = deque([(initial, None, iter(rule_candidates(scene, initial)[:2]))])
        while frontier and len(rounds) < budget and not best.goal_met:
            if perf_counter() >= deadline:
                stop_reason = TIME_LIMIT
                break
            base, parent, candidates = frontier.popleft()
            item = next(candidates, None)
            if item is None:
                continue
            result = trial(scene, base.routes, Move(**item["move"]))
            expired = perf_counter() >= deadline
            rounds.append({
                "move": item["move"], "accepted": False, "parent_trial": parent,
                "previous_rank": base.evaluation.rank, "trial": asdict(result), "expired": expired,
            })
            if expired:
                stop_reason = TIME_LIMIT
                break

            step = len(rounds)
            if result.evaluation.rank < best.evaluation.rank:
                best, selected = result, step
            if parent is None:
                frontier.appendleft((base, parent, candidates))
                frontier.append((result, step, iter(rule_candidates(scene, result))))
            else:
                frontier.append((base, parent, candidates))

    if selected is not None:
        chosen = rounds[selected - 1]
        chosen["accepted"] = True
        if chosen["parent_trial"] is not None:
            rounds[chosen["parent_trial"] - 1]["accepted"] = True
    if best.goal_met:
        stop_reason = "急单均按时"
    elif stop_reason != TIME_LIMIT and len(rounds) == budget:
        stop_reason = "用完试算预算"
    return {
        "goal_met": best.goal_met, "stop_reason": stop_reason, "trial_count": len(rounds),
        "model_calls": 0, "model_tokens": 0, "elapsed_ms": round(1000 * (perf_counter() - start), 2),
        "final": asdict(best), "rounds": rounds,
    }


def ark_ranker():
    from openai import APIError

    client, model = open_ark_client()

    def rank(context: dict) -> tuple[list[int], int | None]:
        timeout = min(25.0, context.pop("available_seconds", 25.0))
        instructions = (
            "你是即时配送候选排序助手。按应由 Python 试算的优先顺序排列所有候选 ID。"
            "从 event.minute 和配送员当前位置计算，未取餐订单要先取餐再送达。"
            "取餐需要等到 ready_minute，取、送各占用 1 分钟，行程是点位的曼哈顿距离。"
            "已取餐订单只需送达。move.stop_number 从 1 起，表示插入目标配送员未完成订单的位置。"
            "优先减少超时急单数、急单超时分钟、普通订单超时分钟、改派数，再考虑行程。"
            '只返回 JSON 对象 {"ranking":[整数ID,...]}，每个候选 ID 恰好出现一次。'
        )
        try:
            response = client.responses.create(
                model=model,
                input=[{"role": "system", "content": instructions},
                       {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
                text={"format": {"type": "json_object"}}, extra_body={"thinking": {"type": "disabled"}},
                max_output_tokens=512, store=False, timeout=timeout,
            )
        except APIError as error:
            status = getattr(error, "status_code", None)
            raise RankingError(f"方舟返回 HTTP {status}。" if status else "方舟连接失败或请求超时。") from None
        if response.status != "completed":
            raise RankingError("方舟没有返回完整排名。")
        try:
            ids = json.loads(response.output_text)["ranking"]
        except (ValueError, TypeError, KeyError):
            raise RankingError("方舟没有返回可解析的候选排名。") from None
        return ids, getattr(response.usage, "total_tokens", None)

    return client, rank, model


def make_report(scene: dict, budget: int, live: bool = False, *, time_limit_ms: int | None = None) -> dict:
    routes = original_routes(scene)
    updated = apply_delay(scene)
    initial = evaluate(updated, routes)
    report = {
        "scene": updated, "budget": budget, "time_limit_ms": time_limit_ms,
        "before_delay": asdict(evaluate(scene, routes)), "no_replan": asdict(initial),
        "rule": run_search(updated, initial, budget, time_limit_ms=time_limit_ms),
        "lookahead": run_lookahead(updated, initial, budget, time_limit_ms=time_limit_ms),
    }
    if live:
        try:
            client, ranker, model = ark_ranker()
        except (ImportError, ValueError) as error:
            report["agent_error"] = str(error)
        else:
            with client:
                report["agent"] = run_search(updated, initial, budget, ranker, time_limit_ms=time_limit_ms)
            report["agent"]["model"] = model
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scenario = parser.add_mutually_exclusive_group()
    scenario.add_argument("--scenario", type=Path)
    scenario.add_argument("--conflict", action="store_true", help="使用两笔急单竞争首站的内置场景")
    parser.add_argument("--budget", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--mode", choices=("rule", "both"), default="rule", help="both 使用项目 .env 中的豆包配置")
    parser.add_argument("--time-limit-ms", type=int, help="每个策略从排序开始可用的墙钟毫秒数")
    parser.add_argument("--output", type=Path, help="将报告和逐轮记录写入 JSON")
    args = parser.parse_args()
    if args.time_limit_ms is not None and args.time_limit_ms <= 0:
        parser.error("--time-limit-ms 必须大于 0。")
    path = CONFLICT if args.conflict else args.scenario or DEMO
    report = make_report(load_scenario(path), args.budget, live=args.mode == "both", time_limit_ms=args.time_limit_ms)
    event = report["scene"]["event"]
    print(f"第 {event['minute']} 分钟收到延误，{event['order_id']} 预计第 {event['ready_minute']} 分钟出餐。")
    print(f"每组最多试算 {args.budget} 次" + (f"｜每组限时 {args.time_limit_ms} ms" if args.time_limit_ms else ""))
    for label, plan in (("原预计", report["before_delay"]), ("继续原路线", report["no_replan"])):
        print(f"{label}｜送达 {plan['arrivals']}｜急单共超时 {plan['evaluation']['urgent_late_minutes']} 分钟")
    for name, label in (("rule", "规则"), ("lookahead", "两步搜索"), ("agent", "豆包")):
        if name in report:
            entry = report[name]
            print(f"{label}｜{entry['stop_reason']}｜试算 {entry['trial_count']} 次｜模型请求 {entry['model_calls']} 次")
            late = entry["final"]["evaluation"]
            print(f"  {len(late['late_urgent_orders'])} 笔急单超时，共 {late['urgent_late_minutes']} 分钟｜耗时 {entry['elapsed_ms']} ms")
            print(f"  送达 {entry['final']['arrivals']}｜改派 {entry['final']['evaluation']['reassignments']}")
    if "agent_error" in report:
        print(f"豆包未运行｜{report['agent_error']}")
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    agent_failed = report.get("agent", {}).get("stop_reason", "").startswith("模型重排失败")
    return int("agent_error" in report or agent_failed)


if __name__ == "__main__":
    raise SystemExit(main())
