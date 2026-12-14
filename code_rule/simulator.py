import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class PlanEvaluation:
    late_urgent_orders: tuple[str, ...]
    urgent_late_minutes: int
    regular_late_minutes: int
    reassignments: tuple[tuple[str, str, str], ...]
    travel_minutes: int

    @property
    def rank(self) -> tuple[int, int, int, int, int]:
        return (
            len(self.late_urgent_orders),
            self.urgent_late_minutes,
            self.regular_late_minutes,
            len(self.reassignments),
            self.travel_minutes,
        )


# 定义时间计算
def calculate_arrivals(scenario: dict, routes: dict[str, list[str]]) -> dict[str, int]:
    arrivals, _ = _calculate_route_times(scenario, routes)
    return arrivals


def _calculate_route_times(
    scenario: dict, routes: dict[str, list[str]]
) -> tuple[dict[str, int], int]:
    if routes.keys()!=scenario["couriers"].keys():
        raise ValueError("路线必须与场景中的配送员一一对应。")

    assigned_orders=Counter(order_id for route in routes.values() for order_id in route)
    if assigned_orders!=Counter(scenario["orders"].keys()):
        raise ValueError("每个场景订单必须在路线中恰好出现一次。")

    arrivals={}
    total_travel = 0
    for courier_id, route in routes.items():
        position=scenario["couriers"][courier_id]["start"]
        time=0
        for order_id in route:
            leg_minutes = scenario["travel_minutes"][position][order_id]
            total_travel += leg_minutes
            time += leg_minutes
            arrivals[order_id]=time
            time += scenario["orders"][order_id]["service_time"]
            position=order_id

    return arrivals, total_travel


def evaluate_plan(
    scenario: dict, routes: dict[str, list[str]], initial_routes: dict[str, list[str]]
) -> PlanEvaluation:
    """按场景截止时间与初始派单计算协调器所需的指标。"""
    arrivals, total_travel = _calculate_route_times(scenario, routes)
    late_urgent_orders = []
    urgent_late_minutes = 0
    regular_late_minutes = 0
    for order_id, order in scenario["orders"].items():
        deadline = order.get("deadline_time")
        if deadline is None or arrivals[order_id] <= deadline:
            continue
        delay = arrivals[order_id] - deadline
        if order.get("urgent", True):
            late_urgent_orders.append(order_id)
            urgent_late_minutes += delay
        else:
            regular_late_minutes += delay

    original_owners = {
        order_id: courier_id for courier_id, route in initial_routes.items() for order_id in route
    }
    reassignments = tuple(
        (order_id, original_owners[order_id], courier_id)
        for courier_id, route in routes.items()
        for order_id in route
        if original_owners[order_id] != courier_id
    )
    return PlanEvaluation(
        tuple(late_urgent_orders),
        urgent_late_minutes,
        regular_late_minutes,
        reassignments,
        total_travel,
    )

# 定义订单转移结构
def transfer_order(
    scenario:dict,
    routes:dict[str, list[str]],
    order_id:str,
    target_courier:str,
    stop_number:int,
)->dict[str,list[str]]:
    source_courier=next(
        (courier_id for courier_id, route in routes.items() if order_id in route), None
    )
    if source_courier is None:
        raise ValueError(f"路线中找不到订单 {order_id}。")
    if target_courier not in routes or target_courier == source_courier:
        raise ValueError(f"请选择另一位配送员")
    if not scenario["couriers"][target_courier]["accepts_new_order"]:
        raise ValueError(f"目标配送员 {target_courier} 当前不能接新单。")
    if not 1<=stop_number<=len(routes[target_courier])+1: #stop_number表示的是第几单/站次
        raise ValueError(f"站次必须在目标路线的有效范围内。")

    # 候选人
    candidate={courier_id: route.copy() for courier_id, route in routes.items()}
    # 从原配送员移除被转移订单
    candidate[source_courier].remove(order_id)
    # 插入到目标配送员指定站次
    candidate[target_courier].insert(stop_number-1, order_id)

    return candidate

def print_plan(label:str, scenario:dict, routes:dict[str,list[str]])->None:
    arrivals = calculate_arrivals(scenario, routes)
    print (label)
    for courier_id, route in routes.items():
        name = scenario["couriers"][courier_id]["name"]
        stops = [f"{order_id}（第{arrivals[order_id]}分钟）" for order_id in route]
        print(f"{name}{'->'.join(stops) or '无订单'}")

    for order_id, order in scenario["orders"].items():
        if "deadline_time" in order:
            deadline=order["deadline_time"]
            delay= max(0,arrivals[order_id]-deadline)
            status=f"超时{delay}分钟" if delay else "按时"
            print(f"{order_id}截止时间为第{deadline}分钟，{status}")

def main()->None:
    scenario_path=Path(__file__).resolve().parent/"scenarios"/"first_dispatch.json"
    with scenario_path.open(encoding="utf-8") as scenario_file:
        scenario=json.load(scenario_file)

    initial_routes={
        courier_id:courier["route"] for courier_id, courier in scenario["couriers"].items()
    }
    print_plan("初始路线", scenario, initial_routes)
    stop_number=1
    candidate=transfer_order(scenario, initial_routes, "U1", "wang", stop_number)
    print()
    print_plan(f"试算方案（把 U1 改派给小王，排第 {stop_number} 站）", scenario, candidate)


if __name__=="__main__":
    main()
