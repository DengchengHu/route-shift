import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from simulator import PlanEvaluation, evaluate_plan, print_plan, transfer_order

ROLES=("时效", "路线", "稳定性")
ROUND_LIMIT=8
METRIC_NAMES=("急单超时数", "急单超时分钟数", "普通订单超时分钟数", "改派数", "行程分钟数")

@dataclass(frozen=True)
class TransferProposal:
    order_id:str
    target_courier:str
    stop_number:int

@dataclass(frozen=True)
class RoundRecord:
    role:str
    proposal:TransferProposal
    accepted:bool
    reason:str

@dataclass(frozen=True)
class PlanSnapshot:
    routes: dict[str, list[str]]
    evaluation: PlanEvaluation


@dataclass(frozen=True)
class RunResult:
    routes:dict[str,list[str]]
    evaluation:PlanEvaluation
    rounds:list[RoundRecord]
    stop_reason:str
    snapshots: tuple[PlanSnapshot, ...] = ()

def explain_change(current:PlanEvaluation, candidate:PlanEvaluation)->str:
    for name, before, after in zip(METRIC_NAMES, current.rank, candidate.rank):
        if before!=after:
            return f"{name} {before} → {after}"
    return "各项指标相同"

def run_fixed_rotation(
        scenario:dict,
        proposals:Sequence[TransferProposal],
        *,
        max_rounds:int=ROUND_LIMIT,
        max_reassignments:int | None=None,
) -> RunResult:
    """每轮试算一条预写建议，只采纳指标有改善的合法方案。"""
    if not 1<= max_rounds <=ROUND_LIMIT:
        raise ValueError(f"轮次预算必须在 1 至 {ROUND_LIMIT} 之间。")
    if max_reassignments is not None and max_reassignments<0:
        raise ValueError("改派数上限必须大于或等于 0。")

    initial_routes={
        courier_id:courier["route"].copy() for courier_id, courier in scenario["couriers"].items()
    }
    routes=initial_routes
    evaluation=evaluate_plan(scenario, routes, initial_routes)
    rounds=[]

    def snapshot() -> PlanSnapshot:
        return PlanSnapshot({courier: route.copy() for courier, route in routes.items()}, evaluation)

    snapshots = [snapshot()]

    def goal_met(plan:PlanEvaluation) -> bool:
        return not plan.late_urgent_orders and (
            max_reassignments is None or len(plan.reassignments)<=max_reassignments
        )

    for index,proposal in enumerate(proposals[:max_rounds]):
        if goal_met(evaluation):
            break

        role=ROLES[index%len(ROLES)]
        try:
            candidate_routes=transfer_order(
                scenario, routes, proposal.order_id, proposal.target_courier, proposal.stop_number
            )
            candidate = evaluate_plan(scenario, candidate_routes, initial_routes)

        except ValueError as error:
            rounds.append(RoundRecord(role, proposal, False, str(error)))
            snapshots.append(snapshots[-1])
            continue

        accepted=candidate.rank<evaluation.rank
        rounds.append(RoundRecord(role, proposal, accepted, explain_change(evaluation, candidate)))
        if accepted:
            routes, evaluation=candidate_routes, candidate
        snapshots.append(snapshot() if accepted else snapshots[-1])

    if goal_met(evaluation):
        stop_reason="达到目标"
    elif len(rounds)==max_rounds:
        stop_reason="次数耗尽"
    else:
        stop_reason="预写建议已用完"
    return RunResult(routes, evaluation, rounds, stop_reason, tuple(snapshots))

def load_demo() -> tuple[dict, tuple[TransferProposal, ...]]:
    scene_path=Path(__file__).resolve().parent/"scenarios"/"first_dispatch.json"
    with scene_path.open(encoding="utf-8") as scene_file:
        scenario=json.load(scene_file)

    proposals=(
        TransferProposal("U2", "li", 1),
        TransferProposal("U2", "zhao", 1),
        TransferProposal("U2", "wang", 2),
        TransferProposal("U1", "wang", 1),
    )
    return scenario, proposals


def main()->None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-rounds", type=int, choices=range(1, ROUND_LIMIT + 1), default=ROUND_LIMIT)
    args=parser.parse_args()

    scenario, proposals = load_demo()
    result=run_fixed_rotation(scenario, proposals, max_rounds=args.max_rounds)
    for index, record in enumerate(result.rounds, start=1):
        proposal=record.proposal
        name=scenario["couriers"].get(proposal.target_courier, {}).get("name", proposal.target_courier)
        decision="采纳" if record.accepted else "拒绝"
        print(
            f"第 {index} 轮｜{record.role}｜{proposal.order_id} 改派给 {name}，{decision}，{record.reason}"
        )

    print(f"\n停止原因  {result.stop_reason}")
    if result.evaluation.late_urgent_orders:
        print(f"未找到可行方案，仍超时的急单  {', '.join(result.evaluation.late_urgent_orders)}")
    else:
        print("已找到可行方案")
    print_plan("当前最佳路线", scenario, result.routes)
    for order_id, original, current in result.evaluation.reassignments:
        couriers = scenario["couriers"]
        print(f"改派 {order_id}  {couriers[original]['name']} → {couriers[current]['name']}")


if __name__ == "__main__":
    main()
