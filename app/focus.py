"""自律监督：抓到前台运行娱乐软件时提醒「现在不是娱乐时间哦」。

名单与监督时段在 config.yaml 的 focus 段配置，也可在设置面板直接编辑。
"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, Signal

from app.persona import in_quiet_hours


class FocusGuard(QObject):
    blocked = Signal(str, str)      # 前台进程名, 命中的名单项

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._last_hit: dict[str, float] = {}
        self._enabled = bool(cfg.get("focus", {}).get("enabled", True))
        self._suppressed = False

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        self.cfg.setdefault("focus", {})["enabled"] = self._enabled

    def set_suppressed(self, suppressed: bool):
        """休息模式下暂停监督。"""
        self._suppressed = bool(suppressed)

    def check(self, process: str, now: float | None = None):
        if not self._enabled or self._suppressed or not process:
            return
        f = self.cfg.get("focus", {})
        hours = str(f.get("active_hours", "") or "").strip()
        if hours and not in_quiet_hours(hours):
            return

        proc = str(process).strip().lower()
        names = [str(x).strip().lower()
                 for x in (f.get("block_list") or []) if str(x).strip()]
        hit = next((n for n in names if proc == n or proc.endswith("\\" + n)
                    or proc.endswith("/" + n)), None)
        if not hit:
            return

        now = now or time.time()
        cooldown = float(f.get("cooldown_minutes", 5)) * 60
        if now - self._last_hit.get(hit, 0.0) < cooldown:
            return
        self._last_hit[hit] = now
        self.blocked.emit(proc, hit)
