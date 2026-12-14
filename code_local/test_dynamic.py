"""保护事件时钟、已取餐约束和策略共用的试算预算。"""

import unittest
from unittest.mock import patch

from .compare import CONFLICT, TIME_LIMIT, make_report, rule_candidates, run_lookahead, run_search
from .simulator import Move, apply_delay, evaluate, load_scenario, original_routes, trial


class DynamicDispatchTests(unittest.TestCase):
    def setUp(self):
        self.scene = load_scenario()
        self.updated = apply_delay(self.scene)
        self.routes = original_routes(self.scene)
        self.after_event = evaluate(self.updated, self.routes)

    def test_delay_shifts_remaining_eta_from_event_time(self):
        before = evaluate(self.scene, self.routes)
        self.assertEqual(before.arrivals, {"A": 12, "B": 9, "U": 18})
        self.assertEqual(self.after_event.arrivals, {"A": 22, "B": 9, "U": 28})
        self.assertEqual(self.after_event.wait_by_order["A"], 10)
        self.assertEqual(self.after_event.evaluation.urgent_late_minutes, 6)

    def test_picked_and_completed_orders_are_protected(self):
        with self.assertRaisesRegex(ValueError, "已取餐"):
            trial(self.updated, self.routes, Move("B", "li", 1))
        with self.assertRaises(ValueError):
            trial(self.updated, self.routes, Move("C", "li", 1))
        self.assertTrue(all(item["move"]["order_id"] in {"A", "U"} for item in rule_candidates(self.updated, self.after_event)))

    def test_rule_resolves_urgent_lateness(self):
        result = make_report(self.scene, 4)["rule"]
        self.assertTrue(result["goal_met"])
        self.assertEqual(result["trial_count"], 1)
        self.assertEqual(result["final"]["arrivals"], {"A": 22, "B": 9, "U": 17})
        self.assertEqual(result["final"]["evaluation"]["reassignments"], (("U", "li", "wang"),))

    def test_ranker_and_rule_use_same_candidates_and_trial_budget(self):
        def weak_ordering(context):
            candidates = context["candidates"]
            self.assertEqual(candidates, rule_candidates(self.updated, self.after_event))
            first_choice = next(item["id"] for item in candidates if item["move"] == {
                "order_id": "U", "target_courier": "wang", "stop_number": 1,
            })
            return [first_choice, *(item["id"] for item in candidates if item["id"] != first_choice)], 42

        result = run_search(self.updated, self.after_event, 1, weak_ordering)
        self.assertEqual(result["trial_count"], 1)
        self.assertEqual(result["model_calls"], 1)
        self.assertEqual(result["model_tokens"], 42)
        self.assertFalse(result["rounds"][0]["accepted"])
        self.assertEqual(result["final"]["routes"], self.routes)

    def test_malformed_model_ranking_preserves_plan(self):
        result = run_search(self.updated, self.after_event, 4, lambda context: ([True], 10))
        self.assertEqual(result["trial_count"], 0)
        self.assertEqual(result["model_calls"], 1)
        self.assertIn("模型重排失败", result["stop_reason"])
        self.assertEqual(result["final"]["routes"], self.routes)


class FirstStopConflictTests(unittest.TestCase):
    def setUp(self):
        self.scene = load_scenario(CONFLICT)
        self.updated = apply_delay(self.scene)
        self.initial = evaluate(self.updated, original_routes(self.scene))

    def test_two_step_keeps_alternative_branch_within_same_budget(self):
        report = make_report(self.scene, 4)
        self.assertEqual(report["before_delay"]["evaluation"]["urgent_late_minutes"], 0)
        self.assertEqual(self.initial.evaluation.urgent_late_minutes, 21)
        self.assertEqual(report["rule"]["trial_count"], report["lookahead"]["trial_count"])
        self.assertEqual(report["rule"]["final"]["evaluation"]["urgent_late_minutes"], 3)
        result = report["lookahead"]
        self.assertTrue(result["goal_met"])
        self.assertEqual(result["final"]["routes"], {"li": ["A"], "wang": ["U"], "zhao": ["V"]})
        self.assertEqual(result["final"]["arrivals"], {"A": 21, "U": 15, "V": 14})
        self.assertEqual([i for i, row in enumerate(result["rounds"], 1) if row["accepted"]], [2, 4])
        self.assertEqual(result["rounds"][3]["parent_trial"], 2)
        self.assertFalse(run_lookahead(self.updated, self.initial, 3)["goal_met"])

    def test_committed_order_is_excluded_from_candidate_pool(self):
        with self.assertRaisesRegex(ValueError, "已锁定"):
            trial(self.updated, self.initial.routes, Move("A", "wang", 1))
        self.assertEqual({item["move"]["order_id"] for item in rule_candidates(self.updated, self.initial)}, {"U", "V"})

    def test_model_reply_after_deadline_cannot_start_a_trial(self):
        seconds = 0.0

        def slow_ranker(context):
            nonlocal seconds
            self.assertEqual(context["available_seconds"], 0.5)
            seconds = 0.7
            return [item["id"] for item in context["candidates"]], 50

        with patch("code_local.compare.perf_counter", side_effect=lambda: seconds):
            result = run_search(self.updated, self.initial, 4, slow_ranker, time_limit_ms=500)
        self.assertEqual(result["stop_reason"], TIME_LIMIT)
        self.assertEqual(result["trial_count"], 0)
        self.assertEqual(result["model_calls"], 1)
        self.assertEqual(result["final"]["routes"], self.initial.routes)
