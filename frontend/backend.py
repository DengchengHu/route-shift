"""把桌面前端接到已有的命令行调度模块。"""

from pathlib import Path
import sys


# code_rule/ 中的脚本沿用顶层导入，仅在加载后端时修改搜索路径。
backend_path = str(Path(__file__).resolve().parents[1] / "code_rule")
sys.path.insert(0, backend_path)
try:
    from coordinator import (
        ROLES, ROUND_LIMIT, PlanSnapshot, RunResult, TransferProposal,
        explain_change, load_demo, run_fixed_rotation,
    )
    from simulator import PlanEvaluation, calculate_arrivals, evaluate_plan, transfer_order
finally:
    sys.path.remove(backend_path)
