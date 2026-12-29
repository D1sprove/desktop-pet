"""Task 6：动画状态机。

状态：idle / thinking / speaking / happy / remind / working / break / sleep
      crawl / shy / warn / rest
- 支持两种动画质量模式：
  * 精致模式 hd（默认）：assets/animations/hd/<state>.gif，统一 60 帧
  * 性能模式 perf：assets/animations/<state>.gif，统一 30 帧（省资源）
  两种模式总周期相同（动作节奏不变），只是帧密度不同。
  缺失对应文件时自动回落到性能模式素材。
- 加载 GIF（QMovie），支持临时状态（带自动过期）+ 基础状态
- 帧率上限：idle_fps（待机）/ active_fps（互动），默认等于素材原生帧率，
  由模式上限（精致 60 / 性能 30）与素材每帧时长共同约束；调低可省电
- 无操作超过 sleep_after_minutes 切打瞌睡动画
"""
from __future__ import annotations

import time
from typing import Dict

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QMovie, QPainter, QPixmap
from PySide6.QtWidgets import QLabel

from app.utils import ANIM_DIR, ANIM_HD_DIR

STATES = ("idle", "thinking", "speaking", "happy", "remind", "working",
          "break", "sleep", "crawl", "shy", "warn", "rest")

# 动画质量模式：hd=精致（60 帧），perf=性能（30 帧）
ANIM_MODES = {
    "hd": "精致模式（60 帧）",
    "perf": "性能模式（30 帧）",
}
MODE_MAX_FPS = {"hd": 60.0, "perf": 30.0}


def normalize_anim_mode(mode) -> str:
    return "perf" if str(mode).strip().lower() == "perf" else "hd"

# 状态显示名
STATE_LABEL = {
    "idle": "发呆中", "thinking": "思考中", "speaking": "说话中", "happy": "开心",
    "remind": "提醒", "working": "专注中", "break": "休息中", "sleep": "打瞌睡",
    "crawl": "爬行中", "shy": "害羞啦", "warn": "认真提醒", "rest": "休息中",
}

_FALLBACK_COLOR = {
    "idle": "#7FB2FF", "thinking": "#B08CFF", "speaking": "#6FD39B",
    "happy": "#FFB36F", "remind": "#FF7B7B", "working": "#4FC3F7",
    "break": "#8BE9C0", "sleep": "#8FA0B8", "crawl": "#7ED6C8",
    "shy": "#FFA8C5", "warn": "#FF9A8B", "rest": "#A8B8E8",
}


def _fallback_pixmap(state: str, size: int = 160) -> QPixmap:
    """素材缺失时的兜底画面（纯色圆 + 状态名）。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(_FALLBACK_COLOR.get(state, "#7FB2FF")))
    p.setPen(Qt.NoPen)
    p.drawEllipse(4, 4, size - 8, size - 8)
    p.setPen(QColor("#20304a"))
    f = QFont("Microsoft YaHei", 11)
    p.setFont(f)
    p.drawText(QRect(0, size - 34, size, 24), Qt.AlignCenter, STATE_LABEL.get(state, state))
    p.end()
    return pm


class AnimationEngine(QObject):
    """管理状态 -> 动画的映射与帧率。UI 层只需 set_state / set_base_state。"""

    state_changed = Signal(str)          # 状态名（供外部同步，比如面板显示）
    frame_ready = Signal(QPixmap)        # 当前帧（也可直接拿 label）

    def __init__(self, cfg: dict, label: QLabel, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.label = label
        self._movies: Dict[str, QMovie] = {}
        self._native_fps: Dict[str, float] = {}
        self._state = ""            # 置空，保证首次 apply_state 会真正挂载动画
        self._base_state = "idle"
        self._override: str | None = None
        self._override_until = 0.0
        self._last_input_ts = time.time()
        self._low_fps = False
        self._crawl_right = False   # 爬行朝向：向右时用镜像素材
        self._mode = normalize_anim_mode(
            (cfg.get("pet", {}) or {}).get("anim_mode", "hd"))
        self._fallback_timer = None

        self._load_movies()

        self._tick = QTimer(self)
        self._tick.setInterval(500)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()

        self.apply_state("idle")

    # ---------------------------------------------------------- 素材
    def _make_movie(self, state: str, suffix: str = ""):
        """按当前画质模式加载 <state><suffix>.gif，缺失时回退到性能模式素材。"""
        path = None
        if self._mode == "hd":
            cand = ANIM_HD_DIR / f"{state}{suffix}.gif"
            if cand.exists():
                path = cand
        if path is None:
            cand = ANIM_DIR / f"{state}{suffix}.gif"
            if cand.exists():
                path = cand
        if path is None and suffix:
            # 只有镜像版缺失时回退到原方向素材（不影响其它状态）
            return self._make_movie(state, "")
        if path is None:
            return None, 0.0
        mv = QMovie(str(path))
        if not mv.isValid():
            return None, 0.0
        mv.setCacheMode(QMovie.CacheAll)
        # 新建的 QMovie 还没定位到首帧时 nextFrameDelay() 返回 0，
        # 先跳到第 0 帧拿到真实帧间隔，才能算出素材原生帧率用于限速。
        delay = 0
        try:
            mv.jumpToFrame(0)
            delay = int(mv.nextFrameDelay())
        except Exception:
            delay = 0
        if delay <= 0:
            delay = 100
        return mv, 1000.0 / max(10, delay)

    def _load_movies(self):
        for mv in self._movies.values():
            try:
                mv.stop()
            except Exception:
                pass
        self._movies = {}
        self._native_fps = {}
        self._mode = normalize_anim_mode(
            (self.cfg.get("pet", {}) or {}).get("anim_mode", "hd"))
        for s in STATES:
            suffix = "_r" if (s == "crawl" and self._crawl_right) else ""
            mv, fps = self._make_movie(s, suffix)
            if mv is None:
                continue
            self._movies[s] = mv
            self._native_fps[s] = fps
        if not self._movies and self._fallback_timer is None:
            # 没有任何素材 -> 用定时器驱动兜底重绘
            self._fallback_timer = QTimer(self)
            self._fallback_timer.timeout.connect(self._draw_fallback)
            self._fallback_timer.start(600)

    def set_crawl_facing(self, right: bool):
        """切换爬行朝向：向右行进用镜像素材 crawl_r.gif，向左用原素材。"""
        right = bool(right)
        if right == self._crawl_right:
            return
        self._crawl_right = right
        mv, fps = self._make_movie("crawl", "_r" if right else "")
        if mv is None:
            return
        old = self._movies.get("crawl")
        if old is not None and old is not mv:
            old.stop()
        self._movies["crawl"] = mv
        self._native_fps["crawl"] = fps
        if self._state == "crawl":
            self.apply_state("crawl", force=True)

    @property
    def mode(self) -> str:
        return self._mode

    def reload_assets(self, mode: str | None = None):
        """切换动画质量模式（hd 精致 60 帧 / perf 性能 30 帧）并立即重载当前状态。"""
        if mode is not None:
            self.cfg.setdefault("pet", {})["anim_mode"] = normalize_anim_mode(mode)
        cur = self._state or "idle"
        self._load_movies()
        if self._movies:
            self.apply_state(cur, force=True)
        else:
            self._draw_fallback()

    def _draw_fallback(self):
        self.label.setPixmap(_fallback_pixmap(self._state))

    @property
    def has_assets(self) -> bool:
        return bool(self._movies)

    # ---------------------------------------------------------- 帧率
    def _fps(self) -> float:
        """播放帧率上限：待机用 idle_fps、临时互动用 active_fps（默认都 60），
        且不超过当前模式上限（精致 60 / 性能 30）与素材原生帧率。

        默认等于素材原生帧率 -> QMovie 以 100% 原速播放，动作节奏与原版一致；
        把 idle_fps / active_fps 调低则按比例减速，适合想更省电或更安静时。
        """
        pc = self.cfg.get("pet", {})
        cap = float(pc.get("active_fps", 60) if self._override
                    else pc.get("idle_fps", 60))
        mode_max = MODE_MAX_FPS.get(self._mode, 60.0)
        native = float(self._native_fps.get(self._state, 0) or 0)
        if native > 0:
            return min(cap, mode_max, native)
        return min(cap, mode_max)

    def _apply_speed(self):
        mv = self._movies.get(self._state)
        if not mv:
            return
        native = self._native_fps.get(self._state, 10.0)
        speed = max(10, int(round(100 * self._fps() / native)))
        if abs(mv.speed() - speed) > 5:
            mv.setSpeed(speed)

    def set_low_fps(self, low: bool):
        """兼容旧接口：空闲降帧已并入 _fps() 逻辑，此方法仅保留。"""
        self._apply_speed()

    # ---------------------------------------------------------- 状态
    @property
    def state(self) -> str:
        return self._state

    def notify_input(self):
        """用户有操作（键鼠/对话），重置瞌睡计时（不改变动画速度）。"""
        self._last_input_ts = time.time()

    def set_base_state(self, state: str):
        """基础状态：idle / working / break（由番茄钟等长期因素决定）。"""
        if state not in STATES:
            return
        self._base_state = state

    def set_state(self, state: str, duration_ms: int = 0):
        """临时状态，duration_ms>0 时到期自动回到基础状态。"""
        if state not in STATES:
            return
        if duration_ms > 0:
            self._override = state
            self._override_until = time.time() + duration_ms / 1000.0
        else:
            self._override = None
            self._override_until = 0.0
            self._base_state = state
        self.apply_state(state)
        self._apply_speed()

    # 兼容命名
    def show_state(self, state: str, duration_ms: int = 0):
        self.set_state(state, duration_ms)

    def apply_state(self, state: str, force: bool = False):
        """挂载并播放对应动画。force=True 时即使状态相同也重新挂载。"""
        if not force and state == self._state and self._movies.get(state) is not None:
            return
        self._state = state
        mv = self._movies.get(state)
        if mv is None:
            self._draw_fallback()
        else:
            for other in self._movies.values():
                if other is not mv:
                    other.stop()
            self.label.setMovie(mv)
            self._apply_speed()
            mv.start()
        self.state_changed.emit(state)

    def _on_tick(self):
        # 1) 临时状态到期
        if self._override and time.time() > self._override_until:
            self._override = None
            self._apply_speed()
        # 2) 瞌睡判定
        sleep_after = float(self.cfg.get("pet", {}).get("sleep_after_minutes", 30)) * 60
        idle_sec = time.time() - self._last_input_ts
        sleepy = idle_sec > sleep_after

        target = self._override or self._base_state
        # 休息模式（躺下盖被子）与爬行中的闲置行为不应被瞌睡动画覆盖
        if sleepy and self._override is None and target not in ("rest", "crawl", "sleep"):
            target = "sleep"
        if target != self._state:
            self.apply_state(target)

    def stop(self):
        for mv in self._movies.values():
            mv.stop()
        self._tick.stop()
