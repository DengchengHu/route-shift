"""RouteShift 的配送试算界面。"""

import os
import sys
from pathlib import Path

from PyQt6.QtCore import QSignalBlocker, QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from frontend.agent import AgentError, AgentRunResult, run_ark_rotation
from frontend.backend import (
    PlanEvaluation,
    RunResult,
    TransferProposal,
    calculate_arrivals,
    evaluate_plan,
    load_demo,
    run_fixed_rotation,
)
from frontend.dropdown import SelectBox
from frontend.route_map import RouteMap
from frontend.settings import load_frontend_settings


STYLE = """
QWidget#page { background: #f1f5f7; }
QLabel { color: #172d37; }
QFrame#hero { background: #132f38; border-radius: 14px; }
QLabel#brand { color: #f7fcfc; font-size: 28px; font-weight: 700; }
QLabel#context, QLabel#budgetLabel { color: #c5dadd; }
QPushButton {
    background: #94ead3; color: #15372e; border: 2px solid transparent;
    border-radius: 7px; padding: 7px 15px; font-weight: 700;
}
QPushButton:hover { background: #b1f2e1; }
QPushButton:focus { border-color: #ffffff; }
QFrame#card, QFrame#panel {
    background: #fff; border: 1px solid #d7e3e6; border-radius: 10px;
}
QLabel#metricName, QLabel#detail { color: #435d67; }
QLabel#metricValue { font-size: 23px; font-weight: 700; }
QLabel#sectionTitle, QLabel#status { font-weight: 700; font-size: 16px; }
QTableWidget {
    color: #172d37; background: #fff; alternate-background-color: #f4f8f9;
    border: none; selection-background-color: #d8f0eb; selection-color: #172d37;
}
QHeaderView::section {
    color: #435d67; background: #eaf1f3; border: 0; padding: 7px 6px;
    font-weight: 600;
}
QTableWidget::item { padding: 3px 6px; }
QTabWidget::pane { border: 0; }
QTabBar::tab { background: transparent; color: #435d67; border: none; padding: 6px 14px; }
QTabBar::tab:selected { color: #155d50; border-bottom: 2px solid #148575; font-weight: 700; }
QFrame#mapPanel { background: #fff; border: 1px solid #d7e3e6; border-radius: 10px; }
QSlider::groove:horizontal { height: 4px; background: #dcebe8; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #4d9b8e; border-radius: 2px; }
QSlider::handle:horizontal {
    background: #fff; border: 2px solid #287e70; border-radius: 6px;
    width: 12px; margin: -5px 0;
}
"""

GOOD = "#16634e"
ATTENTION = "#914411"


def make_table(headers: tuple[str, ...], expanded: tuple[int, ...]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(36)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    for column in expanded:
        header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
    return table


def fill_table(table: QTableWidget, rows: list[tuple[str, ...]]) -> None:
    table.setRowCount(len(rows))
    for row_index, row in enumerate(rows):
        for column_index, text in enumerate(row):
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            table.setItem(row_index, column_index, item)


def table_panel(title: str, table: QTableWidget) -> QFrame:
    panel = QFrame(objectName="panel")
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(12, 10, 12, 8)
    layout.addWidget(QLabel(title, objectName="sectionTitle"))
    layout.addWidget(table)
    return panel


class AgentWorker(QThread):
    progress = pyqtSignal(int, str)
    ready = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, scenario: dict, budget: int, parent: QMainWindow):
        super().__init__(parent)
        self.scenario = scenario
        self.budget = budget

    def run(self) -> None:
        try:
            result = run_ark_rotation(
                self.scenario, max_rounds=self.budget,
                on_progress=self.progress.emit, cancelled=self.isInterruptionRequested,
            )
        except AgentError as error:
            self.failed.emit(str(error))
        except Exception as error:
            self.failed.emit(f"无法执行模型试算（{type(error).__name__}）。")
        else:
            self.ready.emit(result)


class DispatchWindow(QMainWindow):
    def __init__(self, scenario: dict, proposals: tuple[TransferProposal, ...]):
        super().__init__()
        self.scenario = scenario
        self.proposals = proposals
        self.settings = load_frontend_settings()
        self.initial_routes = {
            courier_id: courier["route"] for courier_id, courier in scenario["couriers"].items()
        }
        self.initial_evaluation = evaluate_plan(scenario, self.initial_routes, self.initial_routes)
        self.initial_arrivals = calculate_arrivals(scenario, self.initial_routes)
        self.result: RunResult | AgentRunResult | None = None
        self.worker: AgentWorker | None = None
        self.closing = False
        self.timer = QTimer(self, interval=1100)
        self.timer.timeout.connect(self.advance_replay)

        self.setWindowTitle("RouteShift · 配送调度沙盘")
        self.resize(1240, 840)
        self.setMinimumSize(940, 750)
        page = QWidget(objectName="page")
        self.setCentralWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(11)
        layout.addWidget(self.build_header())

        metrics = QHBoxLayout()
        self.metric_values = []
        for name in ("急单超时数", "急单超时（分钟）", "改派订单数", "总行程（分钟）"):
            card = QFrame(objectName="card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(15, 9, 15, 9)
            card_layout.addWidget(QLabel(name, objectName="metricName"))
            value = QLabel(objectName="metricValue")
            card_layout.addWidget(value)
            self.metric_values.append(value)
            metrics.addWidget(card)
        layout.addLayout(metrics)

        self.status = QLabel("待试算", objectName="status")
        self.detail = QLabel("设置轮次预算，使用预写改派建议试算。", objectName="detail")
        self.detail.setWordWrap(True)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status)
        status_row.addWidget(self.detail, 1)
        layout.addLayout(status_row)

        self.routes_table = make_table(("配送员", "初始路线", "当前最佳路线"), (1, 2))
        self.urgent_table = make_table(("急单", "截止", "初始 ETA", "当前 ETA", "状态"), (4,))
        route_details = QWidget()
        route_row = QHBoxLayout(route_details)
        route_row.setContentsMargins(0, 4, 0, 0)
        route_row.addWidget(table_panel("路线与到达时间（分钟）", self.routes_table), 7)
        route_row.addWidget(table_panel("急单时限（分钟）", self.urgent_table), 4)

        self.rounds_table = make_table(("轮次", "调度视角", "改派建议", "决定", "试算反馈"), (2, 4))
        self.rounds_table.cellClicked.connect(self.jump_to_round)
        tabs = QTabWidget()
        tabs.addTab(self.build_replay(), "地图回放")
        tabs.addTab(route_details, "路线明细")
        layout.addWidget(tabs, 6)
        rounds_panel = table_panel("逐轮记录", self.rounds_table)
        rounds_panel.setMinimumHeight(220)
        layout.addWidget(rounds_panel, 3)
        self.show_frame(0)

    def build_header(self) -> QFrame:
        header = QFrame(objectName="hero")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(19, 12, 19, 12)
        title = QVBoxLayout()
        title.setSpacing(2)
        title.addWidget(QLabel("RouteShift", objectName="brand"))
        context = (
            f"配送调度沙盘 · {len(self.initial_routes)} 名配送员 · "
            f"{len(self.scenario['orders'])} 单 · 固定轮询"
        )
        title.addWidget(QLabel(context, objectName="context"))
        layout.addLayout(title, 1)

        self.mode_picker = SelectBox(minimum_width=132)
        self.mode_picker.setAccessibleName("提案来源")
        self.mode_picker.addItem("预写建议", "scripted")
        self.mode_picker.addItem("豆包 Agent", "agent")
        self.mode_picker.setCurrentIndex(self.mode_picker.findData(self.settings.proposal_source))
        mode_label = QLabel("提案来源", objectName="budgetLabel")
        mode_label.setBuddy(self.mode_picker)

        budget_label = QLabel("轮次预算", objectName="budgetLabel")
        self.budget = SelectBox(minimum_width=82)
        for rounds in range(1, self.settings.max_rounds + 1):
            self.budget.addItem(f"{rounds} 轮", rounds)
        self.budget.setCurrentIndex(self.budget.findData(self.settings.default_rounds))
        self.budget.setToolTip(f"预写模式最多执行 {len(self.proposals)} 条建议，找到可行方案时提前停止。")
        self.budget.setAccessibleName("轮次预算")
        budget_label.setBuddy(self.budget)
        self.run_button = QPushButton("开始试算", objectName="runButton")
        self.run_button.clicked.connect(self.run_simulation)
        layout.addWidget(mode_label)
        layout.addWidget(self.mode_picker)
        layout.addWidget(budget_label)
        layout.addWidget(self.budget)
        layout.addWidget(self.run_button)
        return header

    def build_replay(self) -> QWidget:
        panel = QFrame(objectName="mapPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 8, 12, 9)
        layout.setSpacing(6)
        self.initial_map, self.current_map = RouteMap(self.scenario), RouteMap(self.scenario)
        self.frame_title = QLabel("初始路线", objectName="sectionTitle")
        maps = QHBoxLayout()
        for title, canvas in (
            (QLabel("初始方案", objectName="sectionTitle"), self.initial_map),
            (self.frame_title, self.current_map),
        ):
            column = QVBoxLayout()
            column.addWidget(title)
            column.addWidget(canvas, 1)
            maps.addLayout(column, 1)
            canvas.order_selected.connect(self.select_order)
        layout.addLayout(maps, 1)

        self.order_picker = SelectBox(minimum_width=112)
        self.order_picker.addItem("全部订单", "")
        for order_id in self.scenario["orders"]:
            self.order_picker.addItem(order_id, order_id)
        self.order_picker.setAccessibleName("高亮订单")
        self.order_picker.currentIndexChanged.connect(self.update_maps)
        self.order_detail = QLabel(objectName="detail")
        self.order_detail.setWordWrap(True)
        selection = QHBoxLayout()
        selection.addWidget(QLabel("订单"))
        selection.addWidget(self.order_picker)
        selection.addWidget(self.order_detail, 1)
        for courier_id, courier in self.scenario["couriers"].items():
            legend = QLabel(f"● {courier['name']}")
            legend.setStyleSheet(f"color: {self.initial_map.colors[courier_id]}; font-weight: 600;")
            selection.addWidget(legend)
        layout.addLayout(selection)

        self.play_button = QPushButton("播放", objectName="playButton")
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(self.toggle_replay)
        self.timeline = QSlider(Qt.Orientation.Horizontal)
        self.timeline.setAccessibleName("试算轮次")
        self.timeline.setRange(0, 0)
        self.timeline.valueChanged.connect(self.show_frame)
        self.timeline.sliderPressed.connect(self.stop_replay)
        self.step_label = QLabel(objectName="detail")
        controls = QHBoxLayout()
        controls.addWidget(self.play_button)
        controls.addWidget(self.timeline, 1)
        controls.addWidget(self.step_label)
        layout.addLayout(controls)
        return panel

    def select_order(self, order_id: str) -> None:
        self.order_picker.setCurrentIndex(self.order_picker.findData(order_id))

    def update_maps(self) -> None:
        order = self.order_picker.currentData()
        step = self.timeline.value()
        routes = self.result.snapshots[step].routes if self.result else self.initial_routes
        self.initial_map.set_plan(self.initial_routes, order)
        self.current_map.set_plan(routes, order)
        if order:
            couriers = self.scenario["couriers"]
            before_owner = couriers[self.initial_map.owners[order]]["name"]
            current_owner = couriers[self.current_map.owners[order]]["name"]
            eta = calculate_arrivals(self.scenario, routes)[order]
            self.order_detail.setText(
                f"{order} · 配送员 {before_owner} → {current_owner} · "
                f"ETA {self.initial_arrivals[order]} → {eta} 分钟"
            )
        else:
            self.order_detail.setText("点击地图上的订单可高亮路线 · 外圈标记为急单")

    def toggle_replay(self) -> None:
        if self.timer.isActive():
            self.stop_replay()
            return
        if self.timeline.value() == self.timeline.maximum():
            self.timeline.setValue(0)
        self.play_button.setText("暂停")
        self.timer.start()

    def stop_replay(self) -> None:
        self.timer.stop()
        self.play_button.setText("播放")

    def jump_to_round(self, row: int, _column: int) -> None:
        self.stop_replay()
        self.timeline.setValue(row + 1)

    def advance_replay(self) -> None:
        self.timeline.setValue(self.timeline.value() + 1)
        if self.timeline.value() == self.timeline.maximum():
            self.stop_replay()

    def show_frame(self, step: int) -> None:
        self.step_label.setText(f"{step} / {self.timeline.maximum()} 轮")
        self.frame_title.setText(f"第 {step} 轮后" if step else "试算前")
        if self.result:
            frame = self.result.snapshots[step]
            routes, evaluation = frame.routes, frame.evaluation
        else:
            routes, evaluation = self.initial_routes, self.initial_evaluation
        self.show_plan(routes, evaluation, compared=step > 0)
        self.update_maps()

        late = evaluation.late_urgent_orders
        self.status.setStyleSheet(f"color: {ATTENTION if late else GOOD};")
        if step:
            self.status.setText("仍有急单超时" if late else "当前路线可行")
            self.rounds_table.selectRow(step - 1)
            record = self.result.rounds[step - 1]
            decision = "采纳" if record.accepted else "拒绝"
            detail = f"{record.role} · {decision} · {record.reason}"
            if step == len(self.result.rounds):
                self.status.setText("未找到可行方案" if late else "已找到可行方案")
                detail += f" · {self.result.stop_reason}"
                if late:
                    detail += " · 仍超时 " + "、".join(late)
            explanation = getattr(record, "explanation", "")
            if explanation:
                detail += f" · 模型理由 {explanation}"
            self.detail.setText(detail)
        else:
            if self.result and not self.result.rounds and not late:
                self.status.setText("初始方案可行")
            else:
                self.status.setText("试算前" if self.result else "待试算")
            self.rounds_table.clearSelection()
            self.detail.setText("左侧保留初始方案，右侧跟随回放轮次。")

    def show_plan(
        self, routes: dict[str, list[str]], evaluation: PlanEvaluation, *, compared: bool
    ) -> None:
        arrivals = calculate_arrivals(self.scenario, routes)
        for value, index in zip(self.metric_values, (0, 1, 3, 4)):
            before, after = self.initial_evaluation.rank[index], evaluation.rank[index]
            value.setText(f"{before} → {after}" if compared else str(after))

        route_rows = []
        for courier_id, courier in self.scenario["couriers"].items():
            before = " → ".join(
                f"{order} ({self.initial_arrivals[order]})" for order in self.initial_routes[courier_id]
            )
            after = " → ".join(f"{order} ({arrivals[order]})" for order in routes[courier_id])
            route_rows.append((courier["name"], before or "无订单", after or "无订单"))
        fill_table(self.routes_table, route_rows)

        urgent_rows = []
        for order_id, order in self.scenario["orders"].items():
            deadline = order.get("deadline_time")
            if deadline is None or not order.get("urgent", True):
                continue
            delay = arrivals[order_id] - deadline
            status = f"超时 {delay}" if delay > 0 else "准时"
            urgent_rows.append((
                order_id, str(deadline), str(self.initial_arrivals[order_id]), str(arrivals[order_id]), status,
            ))
        fill_table(self.urgent_table, urgent_rows)
        for row, values in enumerate(urgent_rows):
            self.urgent_table.item(row, 4).setForeground(QColor(GOOD if values[-1] == "准时" else ATTENTION))

    def run_simulation(self) -> None:
        self.stop_replay()
        if self.mode_picker.currentData() == "agent":
            self.start_agent()
        else:
            self.show_result(run_fixed_rotation(
                self.scenario, self.proposals, max_rounds=self.budget.currentData(),
            ))

    def start_agent(self) -> None:
        self.set_agent_busy(True)
        self.status.setText("正在连接方舟")
        self.status.setStyleSheet("")
        self.detail.setText("模型返回建议后，配送校验器会试算并记录决定。")
        self.worker = AgentWorker(self.scenario, self.budget.currentData(), self)
        self.worker.progress.connect(self.show_agent_progress)
        self.worker.ready.connect(self.show_result)
        self.worker.failed.connect(self.show_agent_error)
        self.worker.finished.connect(self.finish_agent)
        self.worker.start()

    def set_agent_busy(self, busy: bool) -> None:
        for control in (self.run_button, self.mode_picker, self.budget, self.timeline, self.rounds_table):
            control.setEnabled(not busy)
        self.play_button.setEnabled(not busy and bool(self.result and self.result.rounds))
        self.run_button.setText("试算中…" if busy else "开始试算")

    def show_agent_progress(self, round_number: int, role: str) -> None:
        if not self.closing:
            self.status.setText("模型试算中")
            self.detail.setText(f"第 {round_number} / {self.budget.currentData()} 轮 · 等待{role}视角的建议")

    def show_agent_error(self, message: str) -> None:
        self.status.setText("模型模式无法启动")
        self.status.setStyleSheet(f"color: {ATTENTION};")
        self.detail.setText(message)

    def finish_agent(self) -> None:
        self.worker.deleteLater()
        self.worker = None
        self.set_agent_busy(False)
        if self.closing:
            self.close()

    def closeEvent(self, event) -> None:
        if self.worker is not None:
            self.closing = True
            self.worker.requestInterruption()
            self.detail.setText("正在结束当前模型请求…")
            event.ignore()
        else:
            super().closeEvent(event)

    def show_result(self, result: RunResult | AgentRunResult) -> None:
        if self.closing:
            return
        self.result = result
        round_rows = []
        for index, record in enumerate(result.rounds, start=1):
            proposal = record.proposal
            action = "无有效建议"
            if proposal:
                courier = self.scenario["couriers"].get(proposal.target_courier, {})
                name = courier.get("name", proposal.target_courier)
                action = f"{proposal.order_id} → {name} · 第 {proposal.stop_number} 站"
            decision = "采纳" if record.accepted else "拒绝"
            feedback = record.reason
            explanation = getattr(record, "explanation", "")
            if explanation:
                feedback += f" · 模型：{explanation}"
            round_rows.append((str(index), record.role, action, decision, feedback))
        fill_table(self.rounds_table, round_rows)
        for row, record in enumerate(result.rounds):
            self.rounds_table.item(row, 3).setForeground(QColor(GOOD if record.accepted else ATTENTION))

        with QSignalBlocker(self.timeline):
            self.timeline.setRange(0, len(result.rounds))
            self.timeline.setValue(len(result.rounds))
        self.play_button.setEnabled(self.worker is None and bool(result.rounds))
        self.show_frame(self.timeline.value())


def configure_app(app: QApplication) -> None:
    # RouteShift's light controls need consistent text roles in Windows dark mode.
    app.setStyle("Fusion")
    palette = app.style().standardPalette()
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(role, QColor("#172d37"))
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#647982"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#d8f0eb"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#172d37"))
    app.setPalette(palette)

    if sys.platform == "win32" and "Microsoft YaHei UI" not in QFontDatabase.families():
        font_path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "msyh.ttc"
        if font_path.is_file():
            QFontDatabase.addApplicationFont(str(font_path))
    font = QFont()
    font.setFamilies(["Inter", "Microsoft YaHei UI"])
    font.setPointSize(10)
    app.setFont(font)
    app.setStyleSheet(STYLE)


def main() -> int:
    app = QApplication(sys.argv)
    configure_app(app)
    try:
        window = DispatchWindow(*load_demo())
    except (OSError, KeyError, ValueError) as error:
        QMessageBox.critical(None, "载入配送场景失败", str(error))
        return 1
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
