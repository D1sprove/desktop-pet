"""Task 8：数据小面板。

右键宠物 / 托盘 -> 打开。展示：
今日活跃时长、应用占比（QPainter 饼图）、token 用量、最近记忆、今日课表、番茄钟状态，
并提供 CSV / JSON 导出。
"""
from __future__ import annotations

import csv
import html
import json
from datetime import datetime

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QTabWidget, QTextEdit,
                               QVBoxLayout, QWidget)

from app.chat import chat_history_days, load_chat_history
from app.collector import app_top, category_stats, export_records, today_stats
from app.memory import MemoryStore
from app.utils import fmt_duration, today_token_usage

CARD_CSS = """
QWidget#card{background:#ffffff;border:1px solid #e3ebf6;border-radius:12px;}
QLabel#title{color:#5b6b82;font-size:12px;}
QLabel#value{color:#1e2733;font-size:22px;font-weight:600;}
QLabel#sub{color:#8a97ab;font-size:11px;}
"""

CAT_COLOR = {
    "browser": "#7FB2FF", "ide": "#B08CFF", "game": "#FF8FA3",
    "office": "#FFC46B", "im": "#6FD39B", "other": "#C3CEDD",
}
CAT_NAME = {
    "browser": "浏览器", "ide": "开发工具", "game": "游戏",
    "office": "办公", "im": "聊天", "other": "其他",
}


class PieChart(QWidget):
    """极简饼图（QPainter 手绘）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data = []
        self.setMinimumHeight(180)

    def set_data(self, data):
        self.data = data or []
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        p.setPen(Qt.NoPen)
        size = min(rect.width(), rect.height()) - 20
        cx, cy = rect.center().x(), rect.center().y()
        r = size / 2
        pie_rect = QRectF(cx - r, cy - r, r * 2, r * 2)

        if not self.data:
            p.setPen(QColor("#8a97ab"))
            p.drawText(rect, Qt.AlignCenter, "暂无数据")
            p.end()
            return

        start = 90 * 16
        for d in self.data:
            angle = int(round(d["ratio"] * 360 * 16))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(CAT_COLOR.get(d["category"], "#C3CEDD")))
            p.drawPie(pie_rect, start, -angle)
            start -= angle

        # 中心留白做环形
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(pie_rect.adjusted(r * 0.52, r * 0.52, -r * 0.52, -r * 0.52))
        p.setPen(QColor("#1e2733"))
        f = QFont("Microsoft YaHei", 11, QFont.Bold)
        p.setFont(f)
        top = max(self.data, key=lambda x: x["ratio"])
        p.drawText(pie_rect, Qt.AlignCenter,
                   f"{CAT_NAME.get(top['category'], top['category'])}\n"
                   f"{top['ratio']*100:.0f}%")
        p.end()


class DataPanel(QWidget):
    """数据小面板主窗口。"""

    def __init__(self, cfg, pomodoro, schedule, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.pomodoro = pomodoro
        self.schedule = schedule
        self.store = MemoryStore()
        self.status_cb = None
        self.clear_chat_cb = None

        self.setWindowTitle("桌宠 · 数据面板")
        self.resize(520, 620)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(
            "QWidget{background:#f4f7fc;color:#1e2733;font-family:'Microsoft YaHei';}"
            "QTabWidget::pane{border:none;background:#f4f7fc;}"
            "QTabBar::tab{padding:8px 18px;background:#e7eefb;border-radius:8px;"
            "margin-right:6px;color:#43536b;}"
            "QTabBar::tab:selected{background:#ffffff;color:#1e2733;font-weight:600;}"
            "QTableWidget{background:#ffffff;border:1px solid #e3ebf6;border-radius:10px;"
            "gridline-color:#eef3fa;}"
            "QHeaderView::section{background:#f0f4fb;padding:6px;border:none;"
            "color:#5b6b82;}"
            "QTextEdit{background:#ffffff;border:1px solid #e3ebf6;border-radius:10px;"
            "padding:8px;}"
            + CARD_CSS)

        tabs = QTabWidget(self)
        tabs.addTab(self._build_overview(), "概览")
        tabs.addTab(self._build_chat(), "聊天记录")
        tabs.addTab(self._build_memory(), "记忆")
        tabs.addTab(self._build_courses(), "课表")
        tabs.addTab(self._build_pomodoro(), "番茄钟/提醒")
        tabs.addTab(self._build_export(), "导出")
        self.tabs = tabs

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.addWidget(tabs)

        self._timer = QTimer(self)
        self._timer.setInterval(5000)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    # ---------------------------------------------------------- 组件
    def _card(self, title: str) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        w.setObjectName("card")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 12, 14, 12)
        t = QLabel(title)
        t.setObjectName("title")
        lay.addWidget(t)
        return w, lay

    def _build_overview(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 10, 6, 6)
        lay.setSpacing(12)

        row = QHBoxLayout()
        c1, l1 = self._card("今日活跃时长")
        self.lbl_active = QLabel("--")
        self.lbl_active.setObjectName("value")
        self.lbl_active_sub = QLabel("--")
        self.lbl_active_sub.setObjectName("sub")
        l1.addWidget(self.lbl_active)
        l1.addWidget(self.lbl_active_sub)

        c2, l2 = self._card("今日 Token 用量")
        self.lbl_token = QLabel("--")
        self.lbl_token.setObjectName("value")
        self.lbl_token_sub = QLabel("--")
        self.lbl_token_sub.setObjectName("sub")
        l2.addWidget(self.lbl_token)
        l2.addWidget(self.lbl_token_sub)

        row.addWidget(c1)
        row.addWidget(c2)
        lay.addLayout(row)

        c3, l3 = self._card("应用占比（今日活跃）")
        body = QHBoxLayout()
        self.pie = PieChart()
        self.pie_legend = QLabel("--")
        self.pie_legend.setWordWrap(True)
        self.pie_legend.setStyleSheet("color:#5b6b82;font-size:12px;")
        body.addWidget(self.pie, 3)
        body.addWidget(self.pie_legend, 2)
        l3.addLayout(body)
        lay.addWidget(c3)

        c4, l4 = self._card("当前状态")
        self.lbl_status = QLabel("--")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color:#5b6b82;font-size:12px;")
        l4.addWidget(self.lbl_status)
        btn_row = QHBoxLayout()
        btn_set = QPushButton("⚙️ 设置")
        btn_rest = QPushButton("🌙 休息模式")
        btn_crawl = QPushButton("🐾 爬一会儿")
        for b in (btn_set, btn_rest, btn_crawl):
            b.setStyleSheet(
                "QPushButton{background:#ffffff;border:1px solid #c9d8ee;border-radius:10px;"
                "padding:8px 14px;color:#1e2733;}"
                "QPushButton:hover{background:#eef4ff;}")
        btn_set.clicked.connect(lambda: self.settings_cb and self.settings_cb())
        btn_rest.clicked.connect(self.on_rest_toggle)
        btn_crawl.clicked.connect(lambda: self.crawl_cb and self.crawl_cb())
        btn_row.addWidget(btn_set)
        btn_row.addWidget(btn_rest)
        btn_row.addWidget(btn_crawl)
        btn_row.addStretch(1)
        l4.addLayout(btn_row)
        lay.addWidget(c4)
        self.settings_cb = None
        self.rest_cb = None
        self.crawl_cb = None
        self.btn_rest = btn_rest
        self.btn_crawl = btn_crawl

        lay.addStretch(1)
        return w

    def _build_chat(self):
        """全量聊天记录回看：按日期筛选、关键词搜索、导出。"""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 10, 6, 6)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        self.chat_day = QComboBox()
        self.chat_day.addItem("全部日期", None)
        self.chat_role = QComboBox()
        for label, role in (("全部角色", None), ("只看我", "user"), ("只看桌宠", "assistant")):
            self.chat_role.addItem(label, role)
        self.chat_search = QLineEdit()
        self.chat_search.setPlaceholderText("搜索聊天内容…")
        self.chat_search.setClearButtonEnabled(True)
        bar.addWidget(self.chat_day, 1)
        bar.addWidget(self.chat_role, 1)
        bar.addWidget(self.chat_search, 2)
        lay.addLayout(bar)

        bar2 = QHBoxLayout()
        b_ref = QPushButton("刷新")
        b_ref.clicked.connect(self.refresh_chat)
        b_exp = QPushButton("导出 JSON")
        b_exp.clicked.connect(self.export_chat)
        b_md = QPushButton("导出 Markdown")
        b_md.clicked.connect(self.export_chat_md)
        b_clr = QPushButton("清空当前会话")
        b_clr.clicked.connect(self.on_clear_chat)
        for b in (b_ref, b_exp, b_md, b_clr):
            bar2.addWidget(b)
        bar2.addStretch(1)
        lay.addLayout(bar2)

        self.chat_view = QTextEdit()
        self.chat_view.setReadOnly(True)
        lay.addWidget(self.chat_view)

        self.chat_count = QLabel("对话保存在本地 data/pet.db")
        self.chat_count.setStyleSheet("color:#8a97ab;font-size:11px;")
        lay.addWidget(self.chat_count)

        self.chat_day.currentIndexChanged.connect(self.refresh_chat)
        self.chat_role.currentIndexChanged.connect(self.refresh_chat)
        self._chat_search_timer = QTimer(self)
        self._chat_search_timer.setSingleShot(True)
        self._chat_search_timer.setInterval(250)
        self._chat_search_timer.timeout.connect(self.refresh_chat)
        self.chat_search.textChanged.connect(
            lambda: self._chat_search_timer.start())

        self._load_chat_days()
        return w

    def _load_chat_days(self):
        days = chat_history_days()
        cur = self.chat_day.currentData() if hasattr(self, "chat_day") else None
        self.chat_day.blockSignals(True)
        self.chat_day.clear()
        self.chat_day.addItem("全部日期", None)
        for d in days:
            self.chat_day.addItem(d, d)
        idx = self.chat_day.findData(cur)
        self.chat_day.setCurrentIndex(idx if idx >= 0 else 0)
        self.chat_day.blockSignals(False)

    def refresh_chat(self):
        try:
            self._load_chat_days()
            day = self.chat_day.currentData()
            kw = self.chat_search.text().strip()
            rows = load_chat_history(day, kw, limit=400,
                                     role=self.chat_role.currentData())
            parts = []
            for r in rows:
                mine = r["role"] == "user"
                who, color, bg = (("我", "#2f6fd0", "#eef5ff") if mine
                                  else ("桌宠", "#3a7a5c", "#f1f8f3"))
                t = datetime.fromtimestamp(r["ts"]).strftime("%m-%d %H:%M")
                body = html.escape(r["content"]).replace("\n", "<br>")
                parts.append(
                    f'<div style="margin:6px 0;">'
                    f'<span style="color:#8a97ab;font-size:10px;">{t}</span> '
                    f'<b style="color:{color};font-size:11px;">{who}</b>'
                    f'<div style="background:{bg};border-radius:8px;padding:7px 10px;'
                    f'font-size:12px;color:#1e2733;">{body}</div></div>')
            self.chat_view.setHtml(
                "".join(parts) or
                "<p style='color:#8a97ab;'>还没有聊天记录，先和桌宠说句话吧～</p>")
            self.chat_count.setText(
                f"显示 {len(rows)} 条 · 全部对话存于本地 data/pet.db"
                "（上下文压缩不删除历史）")
        except Exception:
            pass

    def _chat_rows_for_export(self):
        return load_chat_history(self.chat_day.currentData(),
                                 self.chat_search.text().strip(), limit=10000,
                                 role=self.chat_role.currentData())

    def export_chat(self):
        path = self._save_path("chat_history", "json")
        if not path:
            return
        rows = self._chat_rows_for_export()
        data = [{"time": datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M:%S"),
                 "role": r["role"], "content": r["content"]} for r in rows]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        QMessageBox.information(self, "导出成功", f"{len(data)} 条对话 -> {path}")

    def export_chat_md(self):
        path = self._save_path("chat_history", "md")
        if not path:
            return
        rows = self._chat_rows_for_export()
        lines = ["# 桌宠聊天记录", ""]
        for r in rows:
            t = datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M")
            who = "我" if r["role"] == "user" else "桌宠"
            lines.append(f"**{who}** · {t}\n\n{r['content']}\n")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        QMessageBox.information(self, "导出成功", f"{len(rows)} 条对话 -> {path}")

    def on_clear_chat(self):
        if QMessageBox.question(
                self, "清空当前会话",
                "确定清空当前对话上下文吗？\n"
                "这会删除数据库中的全部聊天记录，且不可恢复。") != QMessageBox.Yes:
            return
        if self.clear_chat_cb:
            self.clear_chat_cb()
        self.refresh_chat()

    def show_tab(self, name: str):
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == name:
                self.tabs.setCurrentIndex(i)
                if name == "聊天记录":
                    self.refresh_chat()
                return

    def _build_memory(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 10, 6, 6)
        self.mem_text = QTextEdit()
        self.mem_text.setReadOnly(True)
        lay.addWidget(self.mem_text)

        row = QHBoxLayout()
        b1 = QPushButton("立即抽取偏好")
        b1.clicked.connect(self.on_extract)
        b2 = QPushButton("刷新")
        b2.clicked.connect(self.refresh)
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch(1)
        lay.addLayout(row)
        self.extract_cb = None
        return w

    def _build_courses(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 10, 6, 6)
        self.course_text = QTextEdit()
        self.course_text.setReadOnly(True)
        lay.addWidget(self.course_text)
        row = QHBoxLayout()
        b1 = QPushButton("从 courses.json 重新导入")
        b1.clicked.connect(self.on_reload_courses)
        row.addWidget(b1)
        row.addStretch(1)
        lay.addLayout(row)
        return w

    def _build_pomodoro(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 10, 6, 6)
        c, l = self._card("番茄钟")
        self.lbl_pomo = QLabel("--")
        self.lbl_pomo.setObjectName("value")
        self.lbl_pomo_sub = QLabel("--")
        self.lbl_pomo_sub.setObjectName("sub")
        l.addWidget(self.lbl_pomo)
        l.addWidget(self.lbl_pomo_sub)
        lay.addWidget(c)

        btns = QHBoxLayout()
        for txt, fn in (("开始专注", lambda: self.pomodoro.start("work")),
                        ("暂停/继续", self.pomodoro.toggle),
                        ("跳过", self.pomodoro.skip)):
            b = QPushButton(txt)
            b.setStyleSheet(
                "QPushButton{background:#ffffff;border:1px solid #c9d8ee;border-radius:10px;"
                "padding:8px 14px;color:#1e2733;}"
                "QPushButton:hover{background:#eef4ff;}")
            b.clicked.connect(fn)
            btns.addWidget(b)
        btns.addStretch(1)
        lay.addLayout(btns)

        self.pomo_log = QTableWidget(0, 4)
        self.pomo_log.setHorizontalHeaderLabels(["阶段", "开始", "时长", "完成"])
        self.pomo_log.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.pomo_log.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(self.pomo_log)

        rem_card, rl = self._card("自定义提醒")
        r1 = QHBoxLayout()
        self.rem_kind = QComboBox()
        self.rem_kind.addItem("每日定时", "daily")
        self.rem_kind.addItem("N 分钟后", "in")
        self.rem_time = QLineEdit("09:00")
        self.rem_time.setFixedWidth(90)
        self.rem_title = QLineEdit()
        self.rem_title.setPlaceholderText("提醒标题，如：交作业")
        b_add = QPushButton("添加提醒")
        b_add.clicked.connect(self.on_add_reminder)
        r1.addWidget(self.rem_kind)
        r1.addWidget(self.rem_time)
        r1.addWidget(self.rem_title, 1)
        r1.addWidget(b_add)
        rl.addLayout(r1)

        self.rem_body = QLineEdit()
        self.rem_body.setPlaceholderText("提醒内容（可选）")
        rl.addWidget(self.rem_body)

        self.rem_table = QTableWidget(0, 3)
        self.rem_table.setHorizontalHeaderLabels(["类型", "时间", "标题"])
        self.rem_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.rem_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.rem_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.rem_table.setMaximumHeight(140)
        rl.addWidget(self.rem_table)
        b_del = QPushButton("删除选中提醒")
        b_del.clicked.connect(self.on_delete_reminder)
        rl.addWidget(b_del)
        lay.addWidget(rem_card)
        self._reminder_ids = []
        self.say_cb = None
        return w

    def _build_export(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 10, 6, 6)
        tip = QLabel(
            "导出今日使用明细（usage_samples）。\n"
            "CSV 含时间戳、进程、分类、CPU/内存、活跃标记；JSON 为原始结构化数据。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#5b6b82;font-size:12px;")
        lay.addWidget(tip)

        for txt, fn in (("导出 CSV", self.export_csv), ("导出 JSON", self.export_json),
                        ("导出记忆 JSON", self.export_memory)):
            b = QPushButton(txt)
            b.setStyleSheet(
                "QPushButton{background:#ffffff;border:1px solid #c9d8ee;border-radius:10px;"
                "padding:10px 16px;color:#1e2733;}"
                "QPushButton:hover{background:#eef4ff;}")
            b.clicked.connect(fn)
            lay.addWidget(b)
        lay.addStretch(1)
        return w

    # ---------------------------------------------------------- 刷新
    def refresh(self):
        try:
            st = today_stats()
            self.lbl_active.setText(fmt_duration(st["active_seconds"]))
            self.lbl_active_sub.setText(
                f"开机采样 {fmt_duration(st['total_seconds'])} · "
                f"活跃占比 {(st['active_seconds']/st['total_seconds']*100 if st['total_seconds'] else 0):.0f}%")
        except Exception:
            pass
        try:
            tu = today_token_usage()
            self.lbl_token.setText(f"{tu['total']:,}")
            self.lbl_token_sub.setText(
                f"prompt {tu['prompt']:,} / completion {tu['completion']:,}")
        except Exception:
            pass
        try:
            cats = category_stats()
            self.pie.set_data(cats)
            tops = app_top(limit=5)
            lines = [f"● {CAT_NAME.get(c['category'], c['category'])} "
                     f"{c['ratio']*100:.0f}%" for c in cats]
            if tops:
                lines.append("")
                lines.append("Top 应用：")
                lines += [f"  {t['process']} {t['ratio']*100:.0f}%" for t in tops]
            self.pie_legend.setText("\n".join(lines))
        except Exception:
            pass
        try:
            from app.settings import env_status_text
            cs = category_stats()
            state_txt, resting = (self.status_cb() if self.status_cb
                                  else ("--", False))
            self.btn_rest.setText("☀️ 结束休息" if resting else "🌙 休息模式")
            self.lbl_status.setText(
                f"桌宠状态：{state_txt}"
                f" ｜ 自律监督：{'开' if self.cfg.get('focus', {}).get('enabled', True) else '关'}"
                f" ｜ 爬行：{'开' if self.cfg.get('pet', {}).get('crawl', {}).get('enabled', True) else '关'}"
                f"\n人格：{self.cfg['personality']['presets'][self.cfg['personality']['active']]['name']}"
                f" ｜ 模型：{self.cfg['api']['flash_model']}"
                f" ｜ API：{env_status_text()}"
                f"\n采样间隔：{self.cfg['collector']['interval_seconds']}s"
                f" ｜ 已采集分类 {len(cs)} 个")
        except Exception:
            pass
        try:
            items = self.store.recent(20)
            tag = {"preference": "偏好", "fact": "事实", "taboo": "禁忌"}
            self.mem_text.setPlainText(
                "\n".join(f"[{tag.get(i['kind'], i['kind'])}] {i['content']}"
                          for i in items) or "还没有记忆，多聊几句试试～")
        except Exception:
            pass
        try:
            self.course_text.setPlainText(self.schedule.today_text())
        except Exception:
            pass
        try:
            self.lbl_pomo.setText(self.pomodoro.status_text())
            s = self.pomodoro.today_summary()
            self.lbl_pomo_sub.setText(f"今日完成 {s['count']} 个番茄 · 专注 {fmt_duration(s['seconds'])}")
            logs = self.pomodoro.recent_logs(10)
            self.pomo_log.setRowCount(len(logs))
            label = {"work": "专注", "break": "短休", "long_break": "长休"}
            for i, lg in enumerate(logs):
                self.pomo_log.setItem(i, 0, QTableWidgetItem(label.get(lg["kind"], lg["kind"])))
                self.pomo_log.setItem(i, 1, QTableWidgetItem(
                    datetime.fromtimestamp(lg["started_at"]).strftime("%H:%M")))
                self.pomo_log.setItem(i, 2, QTableWidgetItem(fmt_duration(lg["actual_seconds"])))
                self.pomo_log.setItem(i, 3, QTableWidgetItem("是" if lg["completed"] else "否"))
        except Exception:
            pass
        try:
            self.refresh_reminders()
        except Exception:
            pass

    # ---------------------------------------------------------- 动作
    def on_rest_toggle(self):
        if self.rest_cb:
            self.rest_cb()
        self.refresh()

    def refresh_reminders(self):
        rs = self.schedule.list_reminders()
        self._reminder_ids = [r["id"] for r in rs]
        self.rem_table.setRowCount(len(rs))
        for i, r in enumerate(rs):
            if r["repeat"] == "daily":
                kind, when = "每天", r["hhmm"] or "--"
            else:
                kind = "一次"
                when = datetime.fromtimestamp(
                    float(r["trigger_at"] or 0)).strftime("%m-%d %H:%M")
            self.rem_table.setItem(i, 0, QTableWidgetItem(kind))
            self.rem_table.setItem(i, 1, QTableWidgetItem(when))
            self.rem_table.setItem(i, 2, QTableWidgetItem(r["title"] or ""))

    def on_add_reminder(self):
        title = self.rem_title.text().strip()
        if not title:
            QMessageBox.warning(self, "缺少标题", "请填写提醒标题。")
            return
        body = self.rem_body.text().strip()
        spec = self.rem_time.text().strip()
        try:
            if self.rem_kind.currentData() == "daily":
                if ":" not in spec:
                    raise ValueError("每日提醒时间需为 HH:MM，例如 09:00")
                h, m = (int(x) for x in spec.split(":", 1))
                if not (0 <= h < 24 and 0 <= m < 60):
                    raise ValueError("时间超出范围")
                self.schedule.add_daily(f"{h:02d}:{m:02d}", title, body)
                when = f"{h:02d}:{m:02d}"
            else:
                mins = float(spec)
                if mins <= 0:
                    raise ValueError("分钟数需大于 0")
                self.schedule.add_in(mins, title, body)
                when = f"{mins:g} 分钟后"
        except Exception as e:
            QMessageBox.warning(self, "时间格式不对", str(e))
            return
        self.rem_title.clear()
        self.rem_body.clear()
        self.refresh_reminders()
        if self.say_cb:
            self.say_cb(f"好～已设好提醒「{title}」（{when}）")

    def on_delete_reminder(self):
        row = self.rem_table.currentRow()
        ids = getattr(self, "_reminder_ids", [])
        if row < 0 or row >= len(ids):
            QMessageBox.information(self, "未选择", "请先选中一条提醒。")
            return
        self.schedule.delete_reminder(ids[row])
        self.refresh_reminders()

    def on_extract(self):
        if self.extract_cb:
            self.extract_cb()

    def on_reload_courses(self):
        n = self.schedule.store.load_from_json()
        QMessageBox.information(self, "课表导入", f"已导入 {n} 门课程")
        self.refresh()

    def _save_path(self, default_name: str, ext: str) -> str:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出", f"{default_name}_{datetime.now():%Y%m%d}.{ext}",
            f"{ext.upper()} 文件 (*.{ext})")
        return path

    def export_csv(self):
        path = self._save_path("usage", "csv")
        if not path:
            return
        rows = export_records()
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["ts", "day", "process", "category",
                                              "window_title", "cpu_percent",
                                              "mem_percent", "active"])
            w.writeheader()
            for r in rows:
                r = dict(r)
                r["ts"] = datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M:%S")
                w.writerow(r)
        QMessageBox.information(self, "导出成功", f"{len(rows)} 条 -> {path}")

    def export_json(self):
        path = self._save_path("usage", "json")
        if not path:
            return
        rows = export_records()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
        QMessageBox.information(self, "导出成功", f"{len(rows)} 条 -> {path}")

    def export_memory(self):
        path = self._save_path("memories", "json")
        if not path:
            return
        data = self.store.all()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        QMessageBox.information(self, "导出成功", f"{len(data)} 条 -> {path}")

    # ---------------------------------------------------------- 生命周期
    def showEvent(self, e):
        self.refresh()
        self.refresh_chat()
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)
