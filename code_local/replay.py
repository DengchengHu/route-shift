"""并排回放延误前的预计路线和延误后的试算。"""

import argparse
import json
import sys
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QMainWindow, QPushButton, QVBoxLayout, QWidget,
)

from frontend.route_map import RouteMap

from .compare import CONFLICT, make_report
from .simulator import DEMO, load_scenario


class ReplayWindow(QMainWindow):
    def __init__(self, report: dict):
        super().__init__()
        self.report = report
        self.scene = report["scene"]
        self.setWindowTitle(f"RouteShift · {self.scene['name']}")
        self.resize(1100, 500)

        points = {}
        for order in self.scene["orders"].values():
            if "pickup" in order:
                points[order["pickup"]] = {}
            points[order["dropoff"]] = order
        map_scene = {**self.scene, "orders": points}
        self.original_map = RouteMap(map_scene)
        self.trial_map = RouteMap(map_scene)
        self.trial_title = QLabel()
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        left = QVBoxLayout()
        left.addWidget(QLabel("延误前预计 · 从事件时刻的位置出发"))
        left.addWidget(self.original_map, 1)
        right = QVBoxLayout()
        right.addWidget(self.trial_title)
        right.addWidget(self.trial_map, 1)
        maps = QHBoxLayout()
        maps.addLayout(left, 1)
        maps.addLayout(right, 1)

        event = self.scene["event"]
        caption = QLabel(f"第 {event['minute']} 分钟收到延误　·　{event['order_id']} 预计第 {event['ready_minute']} 分钟出餐")
        completed = "、".join(f"{key}（第 {record['minute']} 分钟）" for key, record in self.scene["completed"].items())
        locked = "、".join(
            f"{key} 由{self.scene['couriers'][order['picked_by']]['name']}配送"
            for key, order in self.scene["orders"].items() if order.get("picked_by")
        )
        state = QLabel(f"已完成 {completed or '无'}　·　已取餐 {locked or '无'}　·　方框 = 事件时骑手位置")
        self.strategy = QComboBox()
        for key, label in (("rule", "规则贪心"), ("lookahead", "两步搜索"), ("agent", "豆包重排")):
            if key in report:
                self.strategy.addItem(label, key)
        self.step = QComboBox()
        self.play = QPushButton("播放")
        self.timer = QTimer(self, interval=1400)
        self.timer.timeout.connect(self.advance)
        self.play.clicked.connect(self.toggle)
        self.strategy.currentIndexChanged.connect(self.load_steps)
        self.step.currentIndexChanged.connect(self.show_step)
        controls = QHBoxLayout()
        controls.addWidget(self.strategy)
        controls.addWidget(self.step)
        controls.addWidget(self.play)
        controls.addStretch()

        widget = QWidget()
        layout = QVBoxLayout(widget)
        for label in (caption, state):
            layout.addWidget(label)
        layout.addLayout(controls)
        layout.addLayout(maps, 1)
        layout.addWidget(self.summary)
        self.setCentralWidget(widget)
        selected = self.scene["orders"][event["order_id"]]["pickup"]
        self.original_map.set_plan(self.map_routes(report["before_delay"]), selected)
        self.load_steps()

    def map_routes(self, plan: dict) -> dict:
        orders = self.scene["orders"]
        return {
            courier: [point for order_id in route for point in (
                (orders[order_id]["pickup"], orders[order_id]["dropoff"])
                if "pickup" in orders[order_id] and not orders[order_id].get("picked_by")
                else (orders[order_id]["dropoff"],)
            )]
            for courier, route in plan["routes"].items()
        }

    def load_steps(self) -> None:
        self.stop()
        self.run = self.report[self.strategy.currentData()]
        self.step.blockSignals(True)
        self.step.clear()
        self.step.addItems(["延误前的预计", "收到延误 · 继续原路线"])
        for index, record in enumerate(self.run["rounds"], 1):
            self.step.addItem(f"试算 {index} · {self.decision(record)}")
        self.step.addItem("最终采用方案")
        self.step.blockSignals(False)
        self.show_step()

    @staticmethod
    def decision(record: dict) -> str:
        if record.get("expired"):
            return "超过时限"
        if "parent_trial" in record:
            return "入选最终路径" if record["accepted"] else "探索分支"
        return "采纳" if record["accepted"] else "拒绝"

    def show_step(self) -> None:
        index = self.step.currentIndex()
        order_id = self.scene["event"]["order_id"]
        note = ""
        if index == 0:
            plan = self.report["before_delay"]
        elif index == 1:
            plan = self.report["no_replan"]
        elif index == self.step.count() - 1:
            plan = self.run["final"]
            note = self.run["stop_reason"]
            self.stop()
        else:
            record = self.run["rounds"][index - 2]
            plan = record["trial"]
            move = record["move"]
            order_id = move["order_id"]
            name = self.scene["couriers"][move["target_courier"]]["name"]
            note = f"{order_id} → {name}第 {move['stop_number']} 单，{self.decision(record)}"
            if "parent_trial" in record:
                parent = record["parent_trial"]
                note += f"　·　在试算 {parent} 的路线基础上" if parent else "　·　从延误时的原路线出发"
        self.trial_title.setText(self.step.currentText())
        self.trial_map.set_plan(self.map_routes(plan), self.scene["orders"][order_id]["dropoff"])
        arrivals = "　".join(f"{key} 第 {minute} 分钟送达" for key, minute in sorted(plan["arrivals"].items()))
        late = plan["evaluation"]["urgent_late_minutes"]
        wait = plan["wait_by_order"].get(self.scene["event"]["order_id"], 0)
        self.summary.setText(f"{arrivals}　·　急单共超时 {late} 分钟　·　延误单等待 {wait} 分钟\n{note}")

    def advance(self) -> None:
        self.step.setCurrentIndex(self.step.currentIndex() + 1)

    def stop(self) -> None:
        self.timer.stop()
        self.play.setText("播放")

    def toggle(self) -> None:
        if self.timer.isActive():
            self.stop()
            return
        if self.step.currentIndex() == self.step.count() - 1:
            self.step.setCurrentIndex(0)
        self.play.setText("暂停")
        self.timer.start()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--report", type=Path, help="读取已完成的 JSON 对照报告")
    source.add_argument("--conflict", action="store_true", help="回放两笔急单竞争首站的内置场景")
    args = parser.parse_args()
    path = CONFLICT if args.conflict else DEMO
    report = json.loads(args.report.read_text(encoding="utf-8-sig")) if args.report else make_report(load_scenario(path), 4)
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    window = ReplayWindow(report)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
