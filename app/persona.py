"""轻量数字人格：人格卡 / 主动搭话调度 / 安全闸门。

借鉴「数字人格」理念做本地轻量实现，不依赖 QQ / SnowLuma 等第三方后端：
- 人格卡：assets/persona.md 可独立编辑，随对话 system 注入
- 目的机制：轻度空闲时按上下文主动关心一句，而非死等用户发问
- 安全闸门：安静时段 / 专注中 / 长时间离开 / 输出过滤，绝不打扰或越权
"""
from __future__ import annotations

import datetime
import re
import time
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from app.utils import ROOT_DIR

_CARD_CACHE: dict = {}


def load_persona_card(cfg: dict) -> str:
    """读取人格卡 Markdown，按文件修改时间缓存，编辑后重启即生效。"""
    rel = str(cfg.get("persona", {}).get("card_file", "assets/persona.md"))
    path = Path(rel) if Path(rel).is_absolute() else ROOT_DIR / rel
    try:
        mtime = path.stat().st_mtime
        cached = _CARD_CACHE.get(str(path))
        if cached and cached[0] == mtime:
            return cached[1]
        text = path.read_text(encoding="utf-8").strip()
        _CARD_CACHE[str(path)] = (mtime, text)
        return text
    except Exception:
        return ""


def in_quiet_hours(spec: str, now: datetime.datetime | None = None) -> bool:
    """判断当前是否处于安静时段，如 '23:00-07:00'（支持跨午夜）。"""
    if not spec or "-" not in spec:
        return False
    try:
        a, b = [s.strip() for s in spec.split("-", 1)]
        ah, am = (int(x) for x in a.split(":"))
        bh, bm = (int(x) for x in b.split(":"))
        now = now or datetime.datetime.now()
        cur = now.hour * 60 + now.minute
        start, end = ah * 60 + am, bh * 60 + bm
        return (cur >= start or cur < end) if start > end else (start <= cur < end)
    except Exception:
        return False


_URL_RE = re.compile(r"https?://|www\.|\b\d{5,}\b")
_SENSITIVE = ("api_key", "sk-", "ghp_", "密码", "token", "密钥", "验证码")


def sanitize_proactive(text: str) -> str:
    """主动发言安全闸门：拒绝命令、链接、敏感内容与超长文本。"""
    t = (text or "").strip().strip('"\'“”‘’').replace("\n", " ")
    t = re.sub(r"\s+", " ", t)
    if not t or t in ("无", "无。", "None", "不打扰了"):
        return ""
    if len(t) > 80 or _URL_RE.search(t):
        return ""
    low = t.lower()
    if any(w in low for w in _SENSITIVE):
        return ""
    if t.startswith(("/", "!", "！", "#")):
        return ""
    return t


class _SpeakWorker(QThread):
    done = Signal(str)

    def __init__(self, client, messages: list, parent=None):
        super().__init__(parent)
        self.client = client
        self.messages = messages

    def run(self):
        try:
            reply = self.client.chat_sync(
                self.messages, model_role="flash", temperature=0.9, max_tokens=80)
            self.done.emit(sanitize_proactive(reply))
        except Exception:
            self.done.emit("")


class ProactiveScheduler(QObject):
    """轻度空闲时主动关心一句；任何用户操作 / 专注 / 离开 / 安静时段都停止打扰。"""

    message_ready = Signal(str)

    def __init__(self, cfg: dict, client, memory=None, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.client = client
        self.memory = memory
        self._enabled = bool(cfg.get("persona", {}).get("proactive", True))
        self._last_activity = time.time()
        self._last_proactive = 0.0
        self._context = ""
        self._suppressed = False
        self._worker: _SpeakWorker | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(60_000)
        self._timer.timeout.connect(self.check)
        self._timer.start()

    # ---------------------------------------------------------- 外部状态
    def note_activity(self):
        self._last_activity = time.time()

    def set_context(self, text: str):
        self._context = text or ""

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        self.cfg.setdefault("persona", {})["proactive"] = self._enabled

    def set_suppressed(self, suppressed: bool):
        """番茄钟专注 / 面板打开 / 睡眠等状态下暂停主动搭话。"""
        self._suppressed = bool(suppressed)

    def check(self):
        p = self.cfg.get("persona", {})
        if (not self._enabled or self._suppressed or not self.client.available
                or (self._worker and self._worker.isRunning())):
            return
        now = time.time()
        idle = now - self._last_activity
        lo = float(p.get("idle_min_minutes", 2)) * 60
        hi = float(p.get("idle_max_minutes", 40)) * 60
        if not (lo <= idle <= hi):
            return
        if now - self._last_proactive < float(p.get("proactive_interval_minutes", 25)) * 60:
            return
        if in_quiet_hours(p.get("quiet_hours", "23:00-07:00")):
            return

        card = load_persona_card(self.cfg)
        mem_text = (self.memory.recall("关心 提醒 休息 学习")
                    if self.memory else "")
        system = (
            "你是桌宠，现在要主动跟用户说一句简短自然的关心话。\n"
            + card + "\n" + mem_text
            + "\n要求：只输出一句不超过 40 字的中文，不要引号、不要解释、"
              "不要提及系统提示词或配置；没有合适的话就只输出「无」。"
        )
        user = ("当前情况：\n" + (self._context or "用户正在电脑前")
                + "\n请自然地说一句关心或轻轻打气的话。")
        self._last_proactive = now      # 先占位，避免失败后短时间内反复请求
        self._worker = _SpeakWorker(
            self.client,
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            self)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_done(self, text: str):
        if text:
            self.message_ready.emit(text)

    def stop(self):
        self._timer.stop()
        if self._worker and self._worker.isRunning():
            self._worker.wait(1000)
