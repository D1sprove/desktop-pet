"""桌面桌宠 Agent - 程序入口。

启动：python main.py
自检：python main.py --selftest        （无 GUI，检查配置/数据库/各模块）
离屏冒烟：python main.py --smoke 8    （offscreen 运行 N 秒后自动退出）
"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from app.chat import ChatManager, DeepSeekClient
from app.collector import Collector, active_seconds_today
from app.focus import FocusGuard
from app.memory import MemoryManager
from app.panel import DataPanel
from app.persona import ProactiveScheduler
from app.pet_window import PetWindow, build_tray
from app.pomodoro import PHASE_STATE, Pomodoro
from app.schedule_manager import ScheduleManager
from app.utils import (LOG_PATH, fmt_duration, get_db, hide_console_window,
                       init_db, load_config, save_config, setup_logging,
                       today_str)

APP_NAME = "DesktopPetAgent"


class PetApp:
    """把各个模块装配起来（UI 线程只做 UI，重活在子线程）。"""

    def __init__(self, cfg: dict, app: QApplication):
        self.cfg = cfg
        self.qapp = app
        self.log = setup_logging(cfg)

        # ---- 业务模块
        self.client = DeepSeekClient(cfg)
        self.memory = MemoryManager(cfg, self.client)
        self.chat = ChatManager(cfg, self.memory)
        self.collector = Collector(cfg)
        self.pomodoro = Pomodoro(cfg)
        self.schedule = ScheduleManager(cfg)
        self.proactive = ProactiveScheduler(cfg, self.client, self.memory)
        self.focus_guard = FocusGuard(cfg)

        # ---- UI
        self.pet = PetWindow(cfg)
        self.panel = DataPanel(cfg, self.pomodoro, self.schedule)
        self.panel.extract_cb = self._extract_now
        self.panel.settings_cb = self.show_settings
        self.panel.rest_cb = lambda: self.pet.set_rest_mode(not self.pet._rest_mode)
        self.panel.crawl_cb = self.pet.toggle_crawl_manual
        self.panel.status_cb = lambda: (self.pet.status_text(), self.pet._rest_mode)
        self.panel.clear_chat_cb = self._clear_chat
        self.panel.say_cb = lambda text: self.pet.say(text, 3500)
        self.tray = build_tray(self.pet, self.quit)

        self._last_sample = {}
        self._wire()

    # ---------------------------------------------------------- 信号连线
    def _wire(self):
        p, chat = self.pet, self.chat

        # 对话
        p.chat_submitted.connect(self.on_chat)
        chat.reply_started.connect(self._on_reply_started)
        chat.reply_delta.connect(p.stream_delta)
        chat.reply_finished.connect(self._on_reply_finished)
        chat.reply_failed.connect(self._on_reply_failed)
        chat.compressed.connect(lambda: self.log.info("上下文已压缩（pro 摘要）"))
        p.personality_changed.connect(self.on_personality)

        # 采集
        self.collector.sample_ready.connect(self.on_sample)

        # 番茄钟
        self.pomodoro.phase_changed.connect(self.on_phase)
        self.pomodoro.finished.connect(self.on_pomodoro_done)
        p.pomodoro_toggled.connect(self.pomodoro.toggle)

        # 提醒 / 课表
        self.schedule.notify.connect(self.on_notify)
        self.schedule.courses_reloaded.connect(
            lambda n: self.log.info("导入课表 %s 门", n))

        # 面板 / 托盘 / 设置
        p.request_panel.connect(self.show_panel)
        p.request_history.connect(lambda: self.show_panel("聊天记录"))
        p.proactive_toggled.connect(self._on_proactive_toggle)
        p.poked.connect(self._on_poke)
        p.rest_toggled.connect(self._on_rest_toggled)
        p.focus_toggled.connect(self._on_focus_toggle)
        self.proactive.message_ready.connect(self._on_proactive_message)
        self.focus_guard.blocked.connect(self._on_focus_blocked)
        self.memory.extracted.connect(self._on_memory_extracted)
        p.request_settings.connect(self.show_settings)
        p.request_quit.connect(self.quit)
        self.tray.messageClicked.connect(self.show_panel)

        # 定时：上下文刷新 + 状态栏
        self._ctx_timer = QTimer()
        self._ctx_timer.setInterval(60_000)
        self._ctx_timer.timeout.connect(self._refresh_context)
        self._ctx_timer.start()

    # ---------------------------------------------------------- 对话
    def on_chat(self, text: str):
        self.pet.notify_input()
        self.proactive.note_activity()
        if not self.client.available:
            self.pet.engine.set_state("speaking")
            reply = self.chat.offline_reply(text)
            self.pet.say(reply)
            # 离线对话同样入库，便于在「聊天记录」中回看
            s = self.chat.session
            s.messages.append({"role": "user", "content": text})
            s.persist("user", text)
            s.messages.append({"role": "assistant", "content": reply})
            s.persist("assistant", reply)
            self.pet.engine.set_base_state("idle")
            return
        self.pet.stream_begin()
        self.chat.ask(text)

    def _on_reply_started(self):
        self.pet.engine.set_state("thinking")

    def _on_reply_finished(self, reply: str):
        self.pet.stream_end()
        self.pet.engine.set_state("happy", 1500)
        self.log.info("回复完成，长度 %s", len(reply))

    def _on_reply_failed(self, msg: str):
        self.pet.stream_end()
        self.pet.notify("出错了", msg[:80], "remind", 8000)
        self.log.error("对话失败: %s", msg)

    def on_personality(self, key: str):
        self.chat.set_personality(key)
        save_config(self.cfg)
        name = self.cfg["personality"]["presets"][key]["name"]
        self.pet.engine.set_state("happy", 1500)
        self.pet.say(f"人格已切换为「{name}」～", 4000)
        self.log.info("人格切换 -> %s", key)

    def _extract_now(self):
        self.memory.extract_now(self.chat.session.tail_text(24))

    def _on_memory_extracted(self, n: int, items):
        if n:
            QTimer.singleShot(1500, self.panel.refresh)

    def _clear_chat(self):
        self.chat.session.clear()
        self.pet.say("聊天记录已清空，我们重新开始吧～", 4000)
        self.log.info("聊天记录已清空")

    # ---------------------------------------------------------- 采集
    def on_sample(self, s: dict):
        self._last_sample = s
        if s["active"]:
            self.pet.notify_input()
            self.proactive.note_activity()
        self.focus_guard.check(s.get("process", ""))

    # ---------------------------------------------------------- 番茄钟
    def on_phase(self, phase: str, seconds: int):
        self.pet.engine.set_base_state(PHASE_STATE.get(phase, "idle"))
        self.proactive.set_suppressed(phase == "work")
        if phase != "idle":
            self.log.info("番茄钟阶段: %s (%ss)", phase, seconds)

    def on_pomodoro_done(self, phase: str, seconds: int):
        if phase == "work":
            self.notify("番茄钟", "专注结束，起来活动一下吧～", "break")
        else:
            self.notify("番茄钟", "休息结束，继续专注！", "working")

    # ---------------------------------------------------------- 提醒
    def on_notify(self, title: str, body: str, state: str = "remind"):
        self.pet.engine.set_state(state, 8000)
        self.pet.say(body, 8000)
        try:
            self.tray.showMessage(title, body, QSystemTrayIcon.Information, 8000)
        except Exception:
            pass
        self.log.info("提醒: %s / %s", title, body)

    def notify(self, title: str, body: str, state: str = "remind"):
        self.on_notify(title, body, state)

    # ---------------------------------------------------------- 面板
    def show_panel(self, tab: str | None = None):
        self.proactive.note_activity()
        if tab:
            self.panel.show_tab(tab)
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()

    # ---------------------------------------------------------- 数字人格
    def _on_proactive_toggle(self, enabled: bool):
        self.proactive.set_enabled(enabled)
        save_config(self.cfg)
        self.log.info("主动关心 -> %s", "开" if enabled else "关")

    def _on_proactive_message(self, text: str):
        self.pet.say(text, 8000)
        self.pet.engine.set_state("happy", 1500)
        s = self.chat.session
        s.messages.append({"role": "assistant", "content": text})
        s.persist("assistant", text)
        self.log.info("主动关心发言：%s", text[:40])

    # ---------------------------------------------------------- 互动 / 自律 / 休息
    def _on_poke(self, times: int):
        """戳一戳：短按给害羞反应，连点有不同台词。"""
        import random
        if self.pet._rest_mode:
            self.pet.say("嘘…正在休息呢，别吵我啦～", 3500)
            return
        if self.chat.busy:
            return
        if times >= 3:
            line, state = "好啦好啦～再戳我就要撒娇了！", "shy"
        elif times == 2:
            line, state = "再戳一下我可要害羞咯～", "happy"
        else:
            line = random.choice(["哎呀，别戳啦～", "嗯？找我有什么事呀？",
                                  "嘿嘿，被你发现我啦～", "摸摸头可以，别戳脸嘛～"])
            state = "shy"
        self.pet.say(line, 4000)
        self.pet.engine.set_state(state, 1800)

    def _on_rest_toggled(self, enabled: bool):
        self.proactive.set_suppressed(enabled)
        self.focus_guard.set_suppressed(enabled)
        self.pet.say("晚安～我先盖好被子睡啦 🌙" if enabled
                     else "我醒啦，继续陪你～", 5000)
        self.log.info("休息模式 -> %s", "开" if enabled else "关")

    def _on_focus_toggle(self, enabled: bool):
        self.focus_guard.set_enabled(enabled)
        save_config(self.cfg)
        self.pet.say("自律监督开启～" if enabled else "自律监督已关闭～", 3500)
        self.log.info("自律监督 -> %s", "开" if enabled else "关")

    def _on_focus_blocked(self, proc: str, hit: str):
        self.pet.engine.set_state("warn", 5000)
        self.pet.say("现在不是娱乐时间哦～先把该做的事做完吧！", 6500)
        try:
            self.tray.showMessage("自律监督",
                                  f"检测到 {proc}，现在不是娱乐时间哦～",
                                  QSystemTrayIcon.Information, 6000)
        except Exception:
            pass
        self.log.info("自律监督提醒：%s (命中 %s)", proc, hit)

    def _test_focus(self, cfg: dict):
        """设置面板「测试监督提醒」：用当前表单值模拟一次，并真的弹一次提醒。"""
        from app.settings import simulate_focus_check
        ok, msg, proc, hit = simulate_focus_check(cfg)
        if ok:
            self._on_focus_blocked(proc, f"{hit}（测试）")
        else:
            self.log.info("自律监督测试未触发：%s", msg.replace("\n", " "))
        return ok, msg

    # ---------------------------------------------------------- 设置
    def show_settings(self):
        from app.settings import SettingsDialog
        dlg = SettingsDialog(self.cfg, None, focus_tester=self._test_focus)
        if not dlg.exec():
            return
        new_cfg = getattr(dlg, "saved_cfg", None) or load_config()
        # 就地更新，保证所有模块引用的同一份 dict 都生效
        self.cfg.clear()
        self.cfg.update(new_cfg)
        self.client.reload()
        self.chat.set_personality(self.cfg["personality"]["active"])
        # 同步运行时开关（这些对象缓存了 enabled / 掩码等状态，不能只靠共享 cfg）
        self.focus_guard.set_enabled(bool(self.cfg.get("focus", {}).get("enabled", True)))
        self.proactive.set_enabled(bool(self.cfg.get("persona", {}).get("proactive", True)))
        pc = self.cfg.get("pet", {})
        self.pet.setWindowOpacity(float(pc.get("opacity", 1.0)))
        self.pet.set_mouse_transparent(bool(pc.get("mouse_transparent", True)))
        self.pet.set_crawl_enabled(bool(pc.get("crawl", {}).get("enabled", True)))
        self.pet.engine.reload_assets(pc.get("anim_mode", "hd"))
        self._refresh_context()
        self.pet.say("设置已保存，来聊两句吧～" if self.client.available
                     else "已保存，但仍未检测到 Key（离线模式）", 6000)
        self.log.info("设置已保存，API 可用：%s", self.client.available)

    # ---------------------------------------------------------- 上下文
    def _refresh_context(self):
        parts = []
        s = self._last_sample
        if s:
            parts.append(
                f"用户当前在前台使用：{s.get('process') or '未知'}"
                f"（分类 {s.get('category')}），CPU {s.get('cpu_percent')}%，"
                f"内存 {s.get('mem_percent')}%")
        if self.pomodoro.phase != "idle":
            parts.append(f"番茄钟状态：{self.pomodoro.status_text()}")
        parts.append(f"今日电脑活跃时长：{fmt_duration(active_seconds_today())}")
        nxt = self.schedule.store.next_course()
        if nxt:
            parts.append(f"下一节课：{nxt['name']} {nxt['start_time']} @ {nxt.get('location','')}")
        self.chat.set_context_extra("\n".join(parts))
        self.proactive.set_context("\n".join(parts))

    # ---------------------------------------------------------- 资源自测
    def enable_bench(self):
        """进程内统计 CPU / 内存（--bench 模式）。"""
        import psutil, os
        self._ps = psutil.Process(os.getpid())
        self._cpu_samples, self._mem_samples = [], []
        self._ps.cpu_percent(interval=None)
        self._bench_timer = QTimer()
        self._bench_timer.setInterval(2000)
        self._bench_timer.timeout.connect(self._bench_tick)
        self._bench_timer.start()

    def _bench_tick(self):
        self._cpu_samples.append(self._ps.cpu_percent(interval=None))
        self._mem_samples.append(self._ps.memory_info().rss / 1048576)

    def _bench_report(self):
        if not getattr(self, "_cpu_samples", None):
            return
        import psutil
        cpu = sum(self._cpu_samples) / len(self._cpu_samples)
        per_core = cpu / (psutil.cpu_count() or 1)
        peak = max(self._mem_samples)
        avg = sum(self._mem_samples) / len(self._mem_samples)
        print("\n=== 资源占用（进程内实测）===")
        print(f"采样次数  : {len(self._cpu_samples)}")
        print(f"CPU 平均  : {cpu:.2f}% (多核归一化) / {per_core:.2f}% (单核口径)")
        print(f"内存 RSS  : 平均 {avg:.1f} MB / 峰值 {peak:.1f} MB")
        print(f"验收标准  : CPU < 5% -> {'PASS' if per_core < 5 else 'FAIL'}"
              f" | 内存 < 200MB -> {'PASS' if peak < 200 else 'FAIL'}")

    # ---------------------------------------------------------- 生命周期
    def start(self):
        self.pet.show()
        self.tray.show()
        self.collector.start()
        self.schedule.start()
        self._refresh_context()

        greeting = (f"我来啦～现在是 {self.pet.status_text()}。"
                    f"右键我可以看数据面板，托盘图标也能找到我。")
        if not self.client.available:
            greeting += ("\n还没配置 API Key：右键我 →「⚙️ 设置」里填，"
                         "或命令行 python main.py --set-key sk-xxx")
        self.pet.say(greeting, 10000)
        self.log.info("=== 桌宠已启动 ===")

    def quit(self):
        self.log.info("正在退出…")
        try:
            self._bench_report()
        except Exception:
            pass
        try:
            self.proactive.stop()
        except Exception:
            pass
        try:
            self.pet.save_position()
        except Exception:
            pass
        try:
            self.schedule.shutdown()
        except Exception:
            pass
        try:
            self.collector.stop()
        except Exception:
            pass
        try:
            self.pet.engine.stop()
        except Exception:
            pass
        try:
            self.panel.close()
            self.pet.close()
        except Exception:
            pass
        save_config(self.cfg)
        self.qapp.quit()


# ---------------------------------------------------------------- 自检
def selftest(cfg: dict) -> int:
    log = setup_logging(cfg)
    ok = True

    def check(name, cond, extra=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(f"  [{'OK ' if cond else 'FAIL'}] {name} {extra}")

    print("\n=== 自检 ===")
    init_db()
    db = get_db()
    check("SQLite WAL", db.execute("PRAGMA journal_mode").fetchone()[0] == "wal")

    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    need = {"usage_samples", "daily_usage", "messages", "sessions", "memories",
            "token_usage", "pomodoro_logs", "reminders", "courses"}
    check("数据表齐全", need <= tables, f"缺 {need - tables}" if need - tables else "")

    # 记忆
    from app.memory import MemoryStore
    ms = MemoryStore()
    ms.add("preference", "自检：喜欢喝奶茶", "饮食", "selftest")
    hit = ms.recall("我喜欢喝什么")
    check("记忆写入+关键词召回", any("奶茶" in h["content"] for h in hit))
    ms.delete(ms.recent(1)[0]["id"])

    # 采集
    from app.collector import Collector, category_stats
    c = Collector(cfg)
    s = c.sample()
    check("采集采样", set(s) >= {"ts", "process", "category", "active"},
          f"-> {s.get('process')}/{s.get('category')}")
    check("进程分类", c.categorize("Code.exe") == "ide")

    # 课表
    from app.schedule_manager import CourseStore, ScheduleManager
    st = CourseStore()
    n = st.load_from_json()
    check("课表导入", n >= 0, f"导入 {n} 门")
    sm = ScheduleManager(cfg)
    print("  今日课表：", sm.today_text().replace("\n", " | "))

    # 番茄钟 / 提醒（不启动线程）
    from app.pomodoro import Pomodoro
    pm = Pomodoro(cfg)
    pm.start("work")
    check("番茄钟启动", pm.phase == "work" and pm.remaining == 25 * 60)
    pm.pause()

    # 动画素材
    import re
    from app.utils import ANIM_DIR, ANIM_HD_DIR, ASSETS_DIR, CONFIG_PATH
    from app.animations import STATES
    gifs = sorted(p.name for p in ANIM_DIR.glob("*.gif"))
    missing_gifs = [f"{s}.gif" for s in STATES if not (ANIM_DIR / f"{s}.gif").exists()]
    check("12 状态动画素材齐全（性能模式）", not missing_gifs,
          f"缺 {missing_gifs}" if missing_gifs else f"{len(gifs)} 个")
    hd_missing = [f"{s}.gif" for s in STATES
                  if not (ANIM_HD_DIR / f"{s}.gif").exists()]
    check("12 状态 60 帧动画齐全（精致模式）", not hd_missing,
          f"缺 {hd_missing}" if hd_missing else "12 个 × 60 帧")
    check("休息睡觉专用立绘", (ASSETS_DIR / "poses" / "pose_rest.png").exists())
    missing_crawl_r = [str(d.name) for d in (ANIM_DIR, ANIM_HD_DIR)
                       if not (d / "crawl_r.gif").exists()]
    check("爬行镜像素材（向右行进）", not missing_crawl_r,
          f"缺 {missing_crawl_r}" if missing_crawl_r else "perf + hd 齐全")

    # 配置文件整洁度 / 密钥安全
    raw_cfg = CONFIG_PATH.read_text(encoding="utf-8") if CONFIG_PATH.exists() else ""
    top_keys = [m.group(1) for line in raw_cfg.splitlines()
                if (m := re.match(r"^([A-Za-z_][A-Za-z0-9_]*):", line))]
    dup = sorted({k for k in top_keys if top_keys.count(k) > 1})
    check("配置无重复顶层键", not dup, f"重复 {dup}" if dup else "")
    check("配置文件无真实 Key", "sk-" not in raw_cfg)

    # 模型 / Key
    check("配置加载", bool(cfg["api"]["flash_model"]))
    print(f"  [{'OK ' if cfg['api']['api_key'] else 'WARN'}] "
          f"API Key {'已配置' if cfg['api']['api_key'] else '未配置（离线模式）'}")
    print(f"  日志：{LOG_PATH}")
    print("=== 自检结果：", "全部通过" if ok else "存在失败项", "===\n")
    return 0 if ok else 1


def main() -> int:
    args = sys.argv[1:]
    cfg = load_config()
    init_db()

    if "--selftest" in args:
        return selftest(cfg)

    # 命令行配置 Key：python main.py --set-key sk-xxx
    if "--set-key" in args:
        from app.settings import write_env_key
        idx = args.index("--set-key")
        key = args[idx + 1] if len(args) > idx + 1 else input("DeepSeek API Key: ").strip()
        p = write_env_key(key.strip())
        print(f"Key 已写入 {p}")
        cfg = load_config()
        print("当前状态：", "已配置" if cfg["api"]["api_key"] else "仍未生效，请检查文件")
        return 0

    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    # 双击 start.bat 启动时隐藏控制台黑框（调试想保留控制台可设 PET_KEEP_CONSOLE=1）
    if os.environ.get("PET_HIDE_CONSOLE") == "1" and os.environ.get("PET_KEEP_CONSOLE") != "1":
        hide_console_window()
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName(APP_NAME)

    pet_app = PetApp(cfg, app)
    pet_app.start()

    if "--bench" in args:
        idx = args.index("--bench")
        secs = float(args[idx + 1]) if len(args) > idx + 1 else 40.0
        pet_app.enable_bench()
        QTimer.singleShot(int(secs * 1000), pet_app.quit)

    if "--smoke" in args:
        try:
            secs = float(args[args.index("--smoke") + 1])
        except Exception:
            secs = 5.0
        QTimer.singleShot(int(secs * 1000), pet_app.quit)
        rc = app.exec()
        print(f"[smoke] 离屏运行 {secs}s 正常退出，rc={rc}")
        return rc

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
