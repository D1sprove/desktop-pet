"""Task 2：透明置顶宠物窗口 + 气泡 + 托盘。

- 无边框 / 背景透明 / 置顶 / 不进任务栏（Qt.Tool）
- setMask(Alpha) 实现"空白区域鼠标穿透"，宠物本体可拖拽
- 气泡为独立置顶窗口，跟随宠物移动，支持流式追加文本
- 系统托盘图标与右键菜单
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import (QAction, QBitmap, QColor, QFont, QIcon, QImage,
                           QPainter, QPainterPath, QPixmap, QRegion)
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit,
                               QMenu, QPushButton, QSystemTrayIcon, QTextEdit,
                               QVBoxLayout, QWidget)

from app.animations import STATE_LABEL, AnimationEngine
from app.utils import DATA_DIR, ICON_DIR

_STATE_FILE = DATA_DIR / "ui_state.json"

# ---------------------------------------------------------------- 穿透开关
IS_WIN = sys.platform.startswith("win")


def set_click_through(widget: QWidget, enable: bool) -> None:
    """完全鼠标穿透（Windows: WS_EX_TRANSPARENT；其他: Qt 属性）。"""
    if IS_WIN:
        try:
            import ctypes
            from ctypes import wintypes
            GWL_EXSTYLE = -20
            WS_EX_TRANSPARENT = 0x00000020
            hwnd = int(widget.winId())
            get = ctypes.windll.user32.GetWindowLongW
            get.restype = wintypes.LONG
            get.argtypes = [wintypes.HWND, ctypes.c_int]
            style = get(hwnd, GWL_EXSTYLE)
            if enable:
                style |= WS_EX_TRANSPARENT
            else:
                style &= ~WS_EX_TRANSPARENT
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            return
        except Exception:
            pass
    widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, enable)


# ---------------------------------------------------------------- 气泡
class BubbleWindow(QWidget):
    """跟随宠物的气泡窗口，支持流式追加。"""

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool |
            Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        fam = cfg.get("ui", {}).get("font_family", "Microsoft YaHei")
        size = int(cfg.get("ui", {}).get("font_size", 11))
        self.label.setFont(QFont(fam, size))
        self.label.setStyleSheet(
            "QLabel{background:transparent;color:#1e2733;padding:10px 14px;}")
        self.label.setMinimumWidth(120)
        self.label.setMaximumWidth(340)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 16, 18)
        lay.addWidget(self.label)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    # -------------------------------------------------- 内容
    def set_text(self, text: str, auto_hide_ms: int | None = None):
        self.label.setText(text)
        self.label.adjustSize()
        self.adjustSize()
        self._reposition()
        self.show()
        if auto_hide_ms is None:
            auto_hide_ms = int(self.cfg.get("ui", {}).get("bubble_duration_ms", 9000))
        if auto_hide_ms > 0:
            self._hide_timer.start(auto_hide_ms)

    def append_text(self, delta: str):
        self.set_text(self.label.text() + delta, auto_hide_ms=0)

    def clear(self):
        self.label.clear()

    def _reposition(self):
        owner = self.parent()
        if not isinstance(owner, PetWindow):
            return
        g = owner.geometry()
        x = g.center().x() - self.width() // 2
        y = g.top() - self.height() - 6
        # 越界保护
        scr = QApplication.primaryScreen().availableGeometry()
        x = max(scr.left() + 4, min(x, scr.right() - self.width() - 4))
        if y < scr.top() + 4:
            y = g.bottom() + 6
        self.move(x, y)
        self.raise_()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(4, 4, -14, -16)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        # 小尾巴
        tail_y = r.bottom()
        path.moveTo(r.center().x() - 8, tail_y)
        path.lineTo(r.center().x() + 2, tail_y + 14)
        path.lineTo(r.center().x() + 10, tail_y)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 246))
        p.drawPath(path.simplified())
        p.end()


# ---------------------------------------------------------------- 聊天输入框
class ChatInputWindow(QWidget):
    """与气泡同风格的圆角无边框输入卡片：多行自适应、Enter 发送、Esc 关闭。"""

    submitted = Signal(str)
    show_history = Signal()

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool |
            Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(360)

        fam = cfg.get("ui", {}).get("font_family", "Microsoft YaHei")
        self.edit = QTextEdit(self)
        self.edit.setPlaceholderText("说点什么吧…（Enter 发送 / Shift+Enter 换行）")
        self.edit.setFont(QFont(fam, 11))
        self.edit.setStyleSheet(
            "QTextEdit{background:transparent;border:none;padding:2px 4px;"
            "color:#1e2733;}")
        self.edit.setFixedHeight(40)
        self.edit.textChanged.connect(self._auto_resize)
        self.edit.installEventFilter(self)

        # 无操作自动收起：弹出后计时，打字会重新计时，避免打断输入
        self._autoclose = QTimer(self)
        self._autoclose.setSingleShot(True)
        self._autoclose.timeout.connect(self._on_autoclose)
        self.edit.textChanged.connect(self._arm_autoclose)

        tip = QLabel("Enter 发送 · Shift+Enter 换行 · 静置会自动收起")
        tip.setStyleSheet("color:#8a97ab;font-size:10px;background:transparent;")
        btn_hist = QPushButton("📜 聊天记录")
        btn_hist.setCursor(Qt.PointingHandCursor)
        btn_hist.setStyleSheet(
            "QPushButton{background:transparent;border:none;color:#5b86c7;"
            "font-size:11px;padding:2px 4px;}"
            "QPushButton:hover{color:#2f6fd0;text-decoration:underline;}")
        btn_hist.clicked.connect(self.show_history.emit)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(tip)
        bar.addStretch(1)
        bar.addWidget(btn_hist)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(4)
        lay.addLayout(bar)
        lay.addWidget(self.edit)
        self.adjustSize()

    def _auto_resize(self):
        h = max(40, min(112, int(self.edit.document().size().height()) + 12))
        self.edit.setFixedHeight(h)
        self.adjustSize()
        self._reposition()

    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == QEvent.KeyPress:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter):
                if e.modifiers() & Qt.ShiftModifier:
                    return False
                self._send()
                return True
        return super().eventFilter(obj, e)

    def _send(self):
        text = self.edit.toPlainText().strip()
        if not text:
            return
        self.edit.clear()
        self.submitted.emit(text)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(2, 2, -2, -2)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.setPen(QColor("#d6e3f7"))
        p.setBrush(QColor(255, 255, 255, 250))
        p.drawPath(path)
        p.end()

    def _reposition(self):
        owner = self.parent()
        if isinstance(owner, PetWindow):
            g = owner.geometry()
            self.popup(QPoint(g.center().x(), g.top()))

    def popup(self, near: QPoint):
        scr = QApplication.primaryScreen().availableGeometry()
        x = max(scr.left() + 6, min(near.x() - self.width() // 2,
                                   scr.right() - self.width() - 6))
        y = near.y() - self.height() - 16
        if y < scr.top() + 6:
            y = near.y() + 24
        self.move(x, min(y, scr.bottom() - self.height() - 6))
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()
        self._arm_autoclose()

    # ---------------------------------------------------------- 自动收起
    def _autoclose_seconds(self) -> int:
        try:
            val = int(self.cfg.get("ui", {}).get("chat_autoclose_seconds", 30))
        except Exception:
            val = 30
        return max(3, val)

    def _arm_autoclose(self, *_args):
        if self.isVisible():
            self._autoclose.start(self._autoclose_seconds() * 1000)

    def _on_autoclose(self):
        if self.isVisible():
            self.hide()

    def hideEvent(self, e):
        self._autoclose.stop()
        super().hideEvent(e)


# ---------------------------------------------------------------- 宠物窗口
class PetWindow(QWidget):
    chat_submitted = Signal(str)
    request_panel = Signal()
    request_quit = Signal()
    request_settings = Signal()
    personality_changed = Signal(str)
    pomodoro_toggled = Signal()
    double_clicked = Signal()
    request_history = Signal()
    proactive_toggled = Signal(bool)
    poked = Signal(int)             # 短按戳一戳，参数为 3 秒内连点次数
    rest_toggled = Signal(bool)
    focus_toggled = Signal(bool)

    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        pc = cfg.get("pet", {})
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool |
            Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("DesktopPet")
        self.setFixedSize(int(pc.get("width", 180)), int(pc.get("height", 200)))
        self.setWindowOpacity(float(pc.get("opacity", 1.0)))
        if not pc.get("always_on_top", True):
            self.setWindowFlags(self.windowFlags() & ~Qt.WindowStaysOnTopHint)

        self.pet_label = QLabel(self)
        self.pet_label.setGeometry(0, 0, self.width(), self.height())
        self.pet_label.setAlignment(Qt.AlignCenter)
        self.pet_label.setStyleSheet("background:transparent;")

        self.engine = AnimationEngine(cfg, self.pet_label, self)
        self.bubble = BubbleWindow(cfg, self)

        self._drag_offset: QPoint | None = None
        self._mask_state = None
        self._last_activity = time.time()
        self._press_pos: QPoint | None = None
        self._press_ts = 0.0
        self._poke_count = 0
        self._last_poke_ts = 0.0
        self._rest_mode = False

        # 闲置边缘爬行：空闲超过阈值才启动，一有操作立刻停止
        self._crawling = False
        self._crawl_manual = False          # 一键爬行：不受空闲限制，到时或点击才停
        self._crawl_manual_until = 0.0
        self._crawl_phase = "settle"
        self._crawl_dir = 1
        self._crawl_timer = QTimer(self)
        self._crawl_timer.setInterval(120)
        self._crawl_timer.timeout.connect(self._crawl_tick)
        self._idle_check = QTimer(self)
        self._idle_check.setInterval(2000)
        self._idle_check.timeout.connect(self._check_crawl)
        self._idle_check.start()

        self._restore_position()
        self.engine.state_changed.connect(self._on_state_changed)
        # 初始就挂载动画 + 生成穿透遮罩（force 避免"状态相同被跳过"）
        self.engine.apply_state("idle", force=True)

    # ---------------------------------------------------------- 位置
    def _restore_position(self):
        x = int(self.cfg.get("pet", {}).get("x", -1))
        y = int(self.cfg.get("pet", {}).get("y", -1))
        saved = {}
        if _STATE_FILE.exists():
            try:
                saved = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                saved = {}
        if x < 0:
            x = saved.get("x", -1)
        if y < 0:
            y = saved.get("y", -1)
        if x < 0 or y < 0:
            scr = QApplication.primaryScreen().availableGeometry()
            x = scr.right() - self.width() - 40
            y = scr.bottom() - self.height() - 60
        self.move(x, y)

    def save_position(self):
        try:
            data = {}
            if _STATE_FILE.exists():
                data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            data.update({"x": self.x(), "y": self.y()})
            _STATE_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    # ---------------------------------------------------------- 遮罩（穿透）
    def _on_state_changed(self, state: str):
        """按当前帧 Alpha 重建穿透遮罩；拿不到有效帧时退化为椭圆遮罩，
        绝不把整窗裁空（否则宠物会整体不可见）。"""
        if not self.cfg.get("pet", {}).get("mouse_transparent", True):
            return
        mv = self.engine._movies.get(state)
        img = mv.currentImage() if mv is not None else QImage()
        if img.isNull() or not self._has_opaque_body(img):
            self._apply_ellipse_mask()
            return
        try:
            alpha = img.createAlphaMask(Qt.ImageConversionFlag.MonoOnly)
            self.setMask(QRegion(QBitmap.fromImage(alpha)))
        except Exception:
            self._apply_ellipse_mask()

    @staticmethod
    def _has_opaque_body(img: QImage) -> bool:
        """粗采样：不透明像素占比过低说明帧还没解码好，不能用。"""
        w, h = img.width(), img.height()
        if w == 0 or h == 0:
            return False
        img = img.convertToFormat(QImage.Format_ARGB32)
        opaque = 0
        total = 0
        for y in range(0, h, 8):
            for x in range(0, w, 8):
                total += 1
                if img.pixel(x, y) & 0xFF000000:
                    opaque += 1
        return total > 0 and opaque / total > 0.10

    def _apply_ellipse_mask(self):
        r = self.rect()
        self.setMask(QRegion(r.adjusted(
            int(r.width() * 0.08), int(r.height() * 0.05),
            -int(r.width() * 0.08), -int(r.height() * 0.08)), QRegion.Ellipse))

    def set_mouse_transparent(self, enable: bool):
        self.cfg.setdefault("pet", {})["mouse_transparent"] = enable
        if enable:
            self._on_state_changed(self.engine.state)
        else:
            self.clearMask()

    # ---------------------------------------------------------- 闲置爬行
    def notify_input(self):
        """用户有键鼠 / 对话操作：刷新活跃时间并立即停止爬行。"""
        self._last_activity = time.time()
        self.engine.notify_input()
        # 一键手动爬行期间忽略普通键鼠活动（否则刚点完菜单就被自己的鼠标停掉），
        # 由到时自动结束、再点菜单或左键戳一下来停止。
        if self._crawling and not self._crawl_manual:
            self.stop_crawl()

    def crawl_enabled(self) -> bool:
        return bool(self.cfg.get("pet", {}).get("crawl", {}).get("enabled", False))

    def set_crawl_enabled(self, enabled: bool):
        self.cfg.setdefault("pet", {}).setdefault("crawl", {})["enabled"] = bool(enabled)
        if enabled:
            self._last_activity = time.time()
        else:
            self.stop_crawl()

    def _check_crawl(self):
        c = self.cfg.get("pet", {}).get("crawl", {})
        if (not c.get("enabled", False) or self._rest_mode or self._crawling
                or self._drag_offset is not None):
            return
        chat = getattr(self, "_chat", None)
        if chat is not None and chat.isVisible():
            return
        idle_min = float(c.get("idle_minutes", 5))
        if time.time() - self._last_activity >= idle_min * 60:
            self.start_crawl()

    def start_crawl(self, manual: bool = False):
        if self._crawling or self._rest_mode:
            return
        self._crawling = True
        self._crawl_manual = bool(manual)
        c = self.cfg.get("pet", {}).get("crawl", {})
        secs = max(3.0, float(c.get("manual_seconds", 20)))
        self._crawl_manual_until = time.time() + secs if manual else 0.0
        self._crawl_phase = "settle"
        self._base_before_crawl = self.engine._base_state
        self.engine.set_state("crawl")
        self.engine.set_crawl_facing(self._crawl_dir > 0)
        self._crawl_timer.start()

    def stop_crawl(self):
        if not self._crawling:
            return
        self._crawling = False
        self._crawl_manual = False
        self._crawl_manual_until = 0.0
        self._crawl_timer.stop()
        self.engine.set_state(getattr(self, "_base_before_crawl", "idle"))
        # 不覆盖用户手动拖好并保存的位置

    def toggle_crawl_manual(self):
        """一键爬行：立刻开始爬行一段（默认 20 秒），再点一次立即停止。"""
        if self._crawling:
            self.stop_crawl()
            return
        if self._rest_mode:
            self.say("正在休息呢，睡醒了再爬～", 3000)
            return
        self.start_crawl(manual=True)
        self.say("出发！我爬一圈～", 3000)

    # ---------------------------------------------------------- 休息模式
    def set_rest_mode(self, enabled: bool):
        if enabled == self._rest_mode:
            return
        self._rest_mode = bool(enabled)
        if self._rest_mode:
            self.stop_crawl()
            self._base_before_rest = self.engine._base_state
            self.engine.set_state("rest")
        else:
            self.engine.notify_input()
            self.engine.set_state(getattr(self, "_base_before_rest", "idle"))
        self.rest_toggled.emit(self._rest_mode)

    def _crawl_tick(self):
        if not self._crawling or self._drag_offset is not None:
            self.stop_crawl()
            return
        if self._crawl_manual and time.time() >= self._crawl_manual_until:
            self.stop_crawl()
            return
        c = self.cfg.get("pet", {}).get("crawl", {})
        screen = QApplication.screenAt(self.geometry().center()) or QApplication.primaryScreen()
        scr = screen.availableGeometry()
        margin = int(c.get("margin", 8))
        zone = str(c.get("zone", "bottom")).lower()
        step = max(1, int(round(float(c.get("speed", 14)) * 0.12)))
        pos = self.pos()

        if zone == "right":
            tx = scr.right() - self.width() - margin
            ty = scr.bottom() - self.height() - margin
            ty = max(scr.top() + margin, min(ty, scr.bottom() - self.height() - margin))
            if self._crawl_phase == "settle":
                dy = max(-6, min(6, ty - pos.y()))
                self.move(tx, pos.y() + dy)
                if abs(ty - pos.y()) <= 2:
                    self._crawl_phase = "move"
            else:
                ny = pos.y() + self._crawl_dir * step
                min_y, max_y = scr.top() + margin, scr.bottom() - self.height() - margin
                if ny <= min_y:
                    ny, self._crawl_dir = min_y, 1
                elif ny >= max_y:
                    ny, self._crawl_dir = max_y, -1
                self.move(tx, ny)
        else:
            tx = scr.right() - self.width() - margin if self._crawl_phase == "settle" else pos.x()
            ty = scr.bottom() - self.height() - margin
            if self._crawl_phase == "settle":
                dy = max(-6, min(6, ty - pos.y()))
                self.move(pos.x(), pos.y() + dy)
                if abs(ty - pos.y()) <= 2:
                    self._crawl_phase = "move"
                    # 从当前位置向左慢慢逛
                    self._crawl_dir = -1 if pos.x() > scr.left() + (scr.width() - self.width()) // 2 else 1
            else:
                nx = pos.x() + self._crawl_dir * step
                min_x, max_x = scr.left() + margin, scr.right() - self.width() - margin
                if nx <= min_x:
                    nx, self._crawl_dir = min_x, 1
                elif nx >= max_x:
                    nx, self._crawl_dir = max_x, -1
                # 朝向跟随移动方向：向右用镜像素材，向左用原素材
                self.engine.set_crawl_facing(self._crawl_dir > 0)
                self.move(nx, ty)
        self.bubble._reposition()

    # ---------------------------------------------------------- 交互
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press_pos = e.globalPosition().toPoint()
            self._press_ts = time.time()
            self._drag_offset = self._press_pos - self.frameGeometry().topLeft()
            self.notify_input()
            e.accept()
        elif e.button() == Qt.RightButton:
            self._show_menu(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_offset)
            self.bubble._reposition()
            e.accept()

    def mouseReleaseEvent(self, e):
        if self._drag_offset is not None:
            if e.button() == Qt.LeftButton and self._press_pos is not None:
                moved = (e.globalPosition().toPoint() - self._press_pos).manhattanLength()
                elapsed = time.time() - self._press_ts
                if moved < 6 and elapsed < 0.45:
                    self._do_poke()
            self._drag_offset = None
            self._press_pos = None
            self.save_position()
        e.accept()

    def _do_poke(self):
        """短按（非拖拽）视为戳一戳，3 秒内连点会累计次数。"""
        now = time.time()
        self._poke_count = self._poke_count + 1 if now - self._last_poke_ts < 3.0 else 1
        self._last_poke_ts = now
        self.poked.emit(min(self._poke_count, 5))

    def mouseDoubleClickEvent(self, e):
        self.double_clicked.emit()
        self.request_panel.emit()
        e.accept()

    def enterEvent(self, e):
        # 鼠标划过不再触发开心动画（避免看起来"瞎跳"），只算一次交互
        self.notify_input()
        super().enterEvent(e)

    # ---------------------------------------------------------- 菜单
    def _show_menu(self, pos: QPoint):
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#ffffff;border:1px solid #d8e2f0;border-radius:8px;"
            "padding:6px;color:#1e2733;}"
            "QMenu::item{padding:7px 26px 7px 20px;border-radius:6px;}"
            "QMenu::item:selected{background:#eaf2ff;}")

        menu.addAction("📊 数据面板").triggered.connect(self.request_panel.emit)
        menu.addAction("💬 和我聊天").triggered.connect(
            lambda: self._open_chat())
        menu.addAction("⚙️ 设置（API Key）").triggered.connect(self.request_settings.emit)
        menu.addSeparator()

        sub = menu.addMenu("🎭 切换人格")
        cur = self.cfg["personality"]["active"]
        group = []
        for key, val in self.cfg["personality"]["presets"].items():
            act = QAction(f"{val.get('name', key)}{'  ✓' if key == cur else ''}", self)
            act.setCheckable(True)
            act.setChecked(key == cur)
            act.triggered.connect(lambda _=False, k=key: self.personality_changed.emit(k))
            sub.addAction(act)
            group.append(act)

        menu.addAction("🍅 番茄钟 开始/暂停").triggered.connect(self.pomodoro_toggled.emit)
        crawl_now = menu.addAction("⏹ 停止爬行" if self._crawling
                                   else "🐾 现在爬一会儿（一键爬行）")
        crawl_now.triggered.connect(self.toggle_crawl_manual)
        crawl = QAction("🐾 闲置时沿边缘爬行", self)
        crawl.setCheckable(True)
        crawl.setChecked(self.crawl_enabled())
        crawl.triggered.connect(self.set_crawl_enabled)
        menu.addAction(crawl)
        rest = QAction("🌙 休息模式（躺下休息）", self)
        rest.setCheckable(True)
        rest.setChecked(self._rest_mode)
        rest.triggered.connect(lambda c: self.set_rest_mode(c))
        menu.addAction(rest)
        focus = QAction("🛡️ 自律监督（娱乐软件提醒）", self)
        focus.setCheckable(True)
        focus.setChecked(bool(self.cfg.get("focus", {}).get("enabled", True)))
        focus.triggered.connect(self.focus_toggled.emit)
        menu.addAction(focus)
        proactive = QAction("✨ 主动关心（数字人格）", self)
        proactive.setCheckable(True)
        proactive.setChecked(bool(self.cfg.get("persona", {}).get("proactive", True)))
        proactive.triggered.connect(self.proactive_toggled.emit)
        menu.addAction(proactive)
        passthrough = QAction("🖱️ 鼠标穿透（空白区域）", self)
        passthrough.setCheckable(True)
        passthrough.setChecked(bool(self.cfg["pet"].get("mouse_transparent", True)))
        passthrough.triggered.connect(lambda c: self.set_mouse_transparent(c))
        menu.addAction(passthrough)
        menu.addSeparator()
        menu.addAction("❌ 退出").triggered.connect(self.request_quit.emit)
        menu.exec(pos)

    # ---------------------------------------------------------- 聊天框
    def _open_chat(self):
        if not hasattr(self, "_chat") or self._chat is None:
            self._chat = ChatInputWindow(self.cfg, None)
            self._chat.submitted.connect(self.chat_submitted.emit)
            self._chat.show_history.connect(self.request_history.emit)
        self._chat.popup(QPoint(self.geometry().center().x(), self.geometry().top()))

    def open_chat(self):
        self._open_chat()

    # ---------------------------------------------------------- 对外
    def say(self, text: str, auto_hide_ms: int | None = None):
        self.bubble.set_text(text, auto_hide_ms)

    def stream_begin(self):
        self.bubble.clear()
        self.engine.set_state("speaking")

    def stream_delta(self, delta: str):
        self.bubble.append_text(delta)

    def stream_end(self):
        # 立即切回基础状态，避免回复失败/结束后仍停在「说话中」直到下一次 tick
        self.engine.set_base_state("idle")
        self.engine.apply_state("idle", force=True)
        self.bubble._hide_timer.start(
            int(self.cfg.get("ui", {}).get("bubble_duration_ms", 9000)))

    def notify(self, title: str, body: str, state: str = "remind", ms: int = 6000):
        self.engine.set_state(state, ms)
        self.say(body, ms)

    def status_text(self) -> str:
        return STATE_LABEL.get(self.engine.state, self.engine.state)


# ---------------------------------------------------------------- 托盘
def build_tray(pet: PetWindow, on_quit) -> QSystemTrayIcon:
    icon_path = ICON_DIR / "tray.png"
    icon = QIcon(str(icon_path)) if icon_path.exists() else QIcon()
    tray = QSystemTrayIcon(icon, pet)
    tray.setToolTip("桌面桌宠 Agent")

    menu = QMenu()
    menu.setStyleSheet(
        "QMenu{background:#ffffff;border:1px solid #d8e2f0;border-radius:8px;padding:6px;}"
        "QMenu::item{padding:7px 24px;border-radius:6px;color:#1e2733;}"
        "QMenu::item:selected{background:#eaf2ff;}")
    menu.addAction("📊 数据面板").triggered.connect(pet.request_panel.emit)
    menu.addAction("💬 聊天").triggered.connect(pet.open_chat)
    menu.addAction("⚙️ 设置（API Key）").triggered.connect(pet.request_settings.emit)
    menu.addAction("🍅 番茄钟").triggered.connect(pet.pomodoro_toggled.emit)
    menu.addAction("🐾 一键爬行（开/停）").triggered.connect(pet.toggle_crawl_manual)
    menu.addSeparator()
    menu.addAction("❌ 退出").triggered.connect(on_quit)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: pet.open_chat() if reason == QSystemTrayIcon.Trigger else None)
    return tray
