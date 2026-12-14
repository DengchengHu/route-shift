"""从延误事件发生时的状态计算剩余取送路线。"""

import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from code_rule.simulator import PlanEvaluation, transfer_order


DEMO = Path(__file__).with_name("scenarios") / "merchant_delay.json"
Routes = dict[str, list[str]]


@dataclass(frozen=True)
class Move:
    order_id: str
    target_courier: str
    stop_number: int


@dataclass(frozen=True)
class Plan:
    routes: Routes
    arrivals: dict[str, int]
    wait_by_order: dict[str, int]
    evaluation: PlanEvaluation

    @property
    def goal_met(self) -> bool:
        return not self.evaluation.late_urgent_orders


def load_scenario(path: Path = DEMO) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def original_routes(scene: dict) -> Routes:
    return {courier_id: courier["route"].copy() for courier_id, courier in scene["couriers"].items()}


def apply_delay(scene: dict) -> dict:
    event = scene["event"]
    order_id = event["order_id"]
    order = scene["orders"].get(order_id)
    if not order or order.get("picked_by"):
        raise ValueError("出餐延误需要指向一个未取餐的有效订单。")
    if event["ready_minute"] <= order["ready_minute"] or event["ready_minute"] < event["minute"]:
        raise ValueError("更新后的出餐时间必须晚于原预计时间，且不能早于事件时刻。")
    return {**scene, "orders": {**scene["orders"], order_id: {**order, "ready_minute": event["ready_minute"]}}}


def distance(scene: dict, start: str, end: str) -> int:
    x1, y1 = scene["map_points"][start]
    x2, y2 = scene["map_points"][end]
    return abs(x1 - x2) + abs(y1 - y2)


def evaluate(scene: dict, routes: Routes) -> Plan:
    orders = scene["orders"]
    minute = scene["event"]["minute"]
    if routes.keys() != scene["couriers"].keys():
        raise ValueError("路线必须与配送员一一对应。")
    if orders.keys() & scene["completed"].keys() or any(
        record["minute"] > minute or record["courier"] not in routes for record in scene["completed"].values()
    ):
        raise ValueError("已完成订单必须属于已知配送员，且在事件之前或当时已完成。")
    if Counter(order_id for route in routes.values() for order_id in route) != Counter(orders.keys()):
        raise ValueError("每个未完成订单必须在剩余路线中恰好出现一次。")

    owners = {order_id: courier for courier, route in original_routes(scene).items() for order_id in route}
    arrivals, waits = {}, {}
    urgent_late, reassignments = [], []
    travel = urgent_minutes = regular_minutes = 0
    for courier, route in routes.items():
        position = scene["couriers"][courier]["start"]
        clock = minute
        for order_id in route:
            order = orders[order_id]
            if order.get("fixed_courier", courier) != courier:
                raise ValueError(f"{order_id} 已锁定给指定配送员。")
            if order.get("picked_by"):
                if order["picked_by"] != courier:
                    raise ValueError(f"{order_id} 已取餐，必须保留原配送员。")
            else:
                pickup = order["pickup"]
                leg = distance(scene, position, pickup)
                travel += leg
                clock += leg
                waits[order_id] = max(0, order["ready_minute"] - clock)
                clock += waits[order_id] + 1
                position = pickup

            leg = distance(scene, position, order["dropoff"])
            travel += leg
            clock += leg
            arrivals[order_id] = clock
            late = max(0, clock - order["deadline_time"])
            if late and order["urgent"]:
                urgent_late.append(order_id)
                urgent_minutes += late
            elif late:
                regular_minutes += late
            if courier != owners[order_id]:
                reassignments.append((order_id, owners[order_id], courier))
            clock += 1
            position = order["dropoff"]

    metrics = PlanEvaluation(tuple(sorted(urgent_late)), urgent_minutes, regular_minutes, tuple(reassignments), travel)
    return Plan({courier: route.copy() for courier, route in routes.items()}, arrivals, waits, metrics)


def trial(scene: dict, routes: Routes, move: Move) -> Plan:
    order = scene["orders"].get(move.order_id)
    if order and order.get("picked_by"):
        raise ValueError(f"{move.order_id} 已取餐，不能改派。")
    if order and order.get("fixed_courier"):
        raise ValueError(f"{move.order_id} 已锁定给指定配送员。")
    candidate = transfer_order(scene, routes, move.order_id, move.target_courier, move.stop_number)
    return evaluate(scene, candidate)
