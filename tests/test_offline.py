"""离线逻辑测试：不依赖 API Key，覆盖 Task 3/4/5/9/10 的核心逻辑。

运行：python tests/test_offline.py
"""
from __future__ import annotations

import json
import sys
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QCoreApplication  # noqa: E402

from app.utils import get_db, init_db, load_config  # noqa: E402

_app = QCoreApplication(sys.argv)


class FakeClient:
    """模拟 DeepSeek：非流式返回固定串，流式逐字吐出。"""

    def __init__(self):
        self.calls = []

    def chat_sync(self, messages, model_role="pro", **kw):
        self.calls.append(("sync", model_role, messages))
        joined = "".join(m.get("content", "") for m in messages)
        if "偏好抽取器" in joined:
            return ('```json\n[{"kind":"preference","subject":"饮食",'
                    '"content":"爱喝奶茶"}]\n```')
        return "压缩摘要：用户在做桌宠项目，喜欢简洁回复。"

    def chat_stream(self, messages, model_role="flash", **kw):
        self.calls.append(("stream", model_role, messages))
        for ch in "你好呀，我是桌宠～":
            yield ch


# ---------------------------------------------------------------- 测试
class TestConfig(unittest.TestCase):
    def test_load(self):
        cfg = load_config()
        self.assertIn("flash_model", cfg["api"])
        self.assertIn(cfg["personality"]["active"], cfg["personality"]["presets"])
        self.assertGreaterEqual(cfg["collector"]["interval_seconds"], 5)

    def test_wal(self):
        init_db()
        self.assertEqual(get_db().execute("PRAGMA journal_mode").fetchone()[0], "wal")


class TestChat(unittest.TestCase):
    def setUp(self):
        from app.chat import ChatSession
        self.cfg = load_config()
        self.cfg["context"]["max_tokens"] = 200
        self.cfg["context"]["keep_recent"] = 4
        self.client = FakeClient()
        self.sess = ChatSession(self.cfg, self.client, session_id="test_chat")
        self.sess.clear()

    def test_build_system_contains_memory(self):
        ps = self.cfg["personality"]["presets"][self.cfg["personality"]["active"]]
        s = self.sess.build_system("- [偏好] 喜欢喝奶茶", "当前应用：Code.exe")
        self.assertIn(ps["name"] or "", s)
        self.assertIn("喜欢喝奶茶", s)
        self.assertIn("Code.exe", s)
        self.assertIn(datetime.now().strftime("%Y-%m-%d"), s)

    def test_trim_compresses(self):
        for i in range(30):
            self.sess.messages.append({"role": "user", "content": f"第{i}句话内容内容内容"})
        before = len(self.sess.messages)
        self.assertGreater(self.sess.total_tokens(), self.cfg["context"]["max_tokens"])
        ok = self.sess.trim(self.sess.build_system())
        self.assertTrue(ok)
        self.assertLess(len(self.sess.messages), before)
        self.assertIn("压缩摘要", self.sess.summary)
        # 压缩用的是 pro 模型
        self.assertTrue(any(c[0] == "sync" and c[1] == "pro" for c in self.client.calls))

    def test_stream_worker(self):
        from app.chat import StreamWorker
        w = StreamWorker(self.client, [{"role": "user", "content": "hi"}], "flash")
        got = []
        full = []
        w.delta.connect(got.append)
        w.finished.connect(full.append)
        w.start()
        deadline = time.time() + 5
        while w.isRunning() and time.time() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.02)
        QCoreApplication.processEvents()
        self.assertEqual("".join(got), "你好呀，我是桌宠～")
        self.assertEqual(full[0], "你好呀，我是桌宠～")


class TestMemory(unittest.TestCase):
    def setUp(self):
        from app.memory import MemoryManager, MemoryStore
        self.cfg = load_config()
        self.store = MemoryStore()
        self.mm = MemoryManager(self.cfg, FakeClient())

    def test_add_and_recall(self):
        self.store.add("preference", "喜欢喝冰美式", "饮食", "test")
        hits = self.store.recall("我喜欢喝什么")
        self.assertTrue(any("冰美式" in h["content"] for h in hits),
                        f"召回失败: {hits}")
        for h in self.store.recent(50):
            if h["content"] == "喜欢喝冰美式":
                self.store.delete(h["id"])

    def test_parse_extract_json(self):
        from app.memory import _ExtractWorker
        raw = '```json\n[{"kind":"preference","subject":"饮食","content":"爱喝奶茶"},' \
              '{"kind":"taboo","subject":"话题","content":"不要提前任"}]\n```'
        items = _ExtractWorker._parse(raw)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["kind"], "preference")
        self.assertEqual(items[1]["kind"], "taboo")
        self.assertEqual(_ExtractWorker._parse("没有可抽取的内容"), [])

    def test_extract_flow(self):
        got = []
        self.mm.extracted.connect(lambda n, items: got.append((n, items)))
        self.mm.extract_now("user: 我喜欢喝奶茶\nassistant: 记住啦")
        deadline = time.time() + 5
        while not got and time.time() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.02)
        self.assertTrue(got, "抽取线程未返回结果")
        n, items = got[0]
        self.assertGreater(n, 0)
        self.assertEqual(items[0]["content"], "爱喝奶茶")
        self.store.delete(self.store.recent(1)[0]["id"])

    def test_render(self):
        self.assertEqual(self.store.render([]), "")
        txt = self.store.render([{"kind": "taboo", "content": "别提前任"}])
        self.assertIn("禁忌", txt)


class TestCollector(unittest.TestCase):
    def test_categorize(self):
        from app.collector import Collector
        c = Collector(load_config())
        self.assertEqual(c.categorize("Code.exe"), "ide")
        self.assertEqual(c.categorize("chrome.exe"), "browser")
        self.assertEqual(c.categorize("WeChat.exe"), "im")
        self.assertEqual(c.categorize("someRandom.exe"), "other")

    def test_sample_shape(self):
        from app.collector import Collector
        s = Collector(load_config()).sample()
        for k in ("ts", "day", "process", "category", "cpu_percent",
                  "mem_percent", "active"):
            self.assertIn(k, s)


class TestSchedule(unittest.TestCase):
    def setUp(self):
        from app.schedule_manager import ScheduleManager
        self.cfg = load_config()
        self.sm = ScheduleManager(self.cfg)
        self.sm.store.sync_to_db([
            {"name": "数据挖掘", "location": "教三-301", "weekday": 1,
             "start_time": "08:00", "end_time": "09:40", "weeks": "1-16"},
            {"name": "机器学习", "location": "A202", "weekday": 3,
             "start_time": "10:00", "end_time": "11:40", "weeks": "1-16"},
        ])

    def test_weeks_parse(self):
        from app.schedule_manager import _parse_weeks
        self.assertEqual(len(_parse_weeks("1-16")), 16)
        self.assertEqual(_parse_weeks("1,3,5"), {1, 3, 5})

    def test_next_course(self):
        now = datetime.now().replace(hour=7, minute=30, second=0)
        wd = now.weekday() + 1
        if wd == 1:
            nxt = self.sm.store.next_course(now)
            self.assertEqual(nxt["name"], "数据挖掘")

    def test_reminders(self):
        rid = self.sm.add_daily("07:30", "早读", "背单词")
        self.assertIn(rid, [r["id"] for r in self.sm.list_reminders()])
        rid2 = self.sm.add_in(1, "喝水", "起来喝水")
        self.assertIn(rid2, [r["id"] for r in self.sm.list_reminders()])
        self.sm.delete_reminder(rid)
        self.sm.delete_reminder(rid2)
        self.assertNotIn(rid, [r["id"] for r in self.sm.list_reminders()])


class TestPomodoro(unittest.TestCase):
    def test_cycle(self):
        from app.pomodoro import Pomodoro
        cfg = load_config()
        cfg["pomodoro"]["work_minutes"] = 1
        cfg["pomodoro"]["break_minutes"] = 1
        cfg["pomodoro"]["auto_start_break"] = True
        pm = Pomodoro(cfg)
        done = []
        pm.finished.connect(lambda k, s: done.append(k))
        pm.start("work")
        self.assertEqual(pm.phase, "work")
        self.assertEqual(pm.remaining, 60)
        pm.remaining = 1
        pm._on_tick()
        self.assertEqual(done, ["work"])
        self.assertEqual(pm.phase, "break")
        pm.stop(completed=False)
        self.assertEqual(pm.phase, "idle")
        self.assertIn("番茄钟", pm.status_text())


class TestPolish(unittest.TestCase):
    """完善阶段的回归测试：配置安全、记录筛选、安全闸门、素材完整。"""

    def test_save_config_sanitizes(self):
        import tempfile
        from pathlib import Path
        from app.utils import save_config, DEFAULT_CONFIG
        cfg = dict(DEFAULT_CONFIG)
        cfg["api"] = dict(DEFAULT_CONFIG["api"], api_key="sk-should-never-be-saved")
        cfg["legacy_top_key"] = {"x": 1}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.yaml"
            save_config(cfg, p)
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("sk-should-never-be-saved", text)
            self.assertNotIn("legacy_top_key", text)
            self.assertIn("api_key: ''", text)

    def test_chat_history_role_filter(self):
        from app.chat import load_chat_history
        from app.utils import db_tx
        tag = "unit_test_role_filter_9f2a"
        with db_tx() as db:
            db.execute("INSERT INTO messages(session_id, role, content, ts)"
                       " VALUES(?,?,?,?)", ("unit", "user", tag, time.time()))
            db.execute("INSERT INTO messages(session_id, role, content, ts)"
                       " VALUES(?,?,?,?)", ("unit", "assistant", tag, time.time()))
        try:
            rows = load_chat_history(keyword=tag, role="user")
            self.assertEqual([r["role"] for r in rows], ["user"])
            rows = load_chat_history(keyword=tag, role="assistant")
            self.assertEqual([r["role"] for r in rows], ["assistant"])
        finally:
            with db_tx() as db:
                db.execute("DELETE FROM messages WHERE content=?", (tag,))

    def test_proactive_guard(self):
        from app.persona import in_quiet_hours, sanitize_proactive
        import datetime
        self.assertTrue(in_quiet_hours("23:00-07:00",
                                       datetime.datetime(2026, 1, 1, 23, 30)))
        self.assertTrue(in_quiet_hours("23:00-07:00",
                                       datetime.datetime(2026, 1, 1, 2, 0)))
        self.assertFalse(in_quiet_hours("23:00-07:00",
                                        datetime.datetime(2026, 1, 1, 12, 0)))
        self.assertEqual(sanitize_proactive("记得喝水哦～"), "记得喝水哦～")
        self.assertEqual(sanitize_proactive("看 https://a.com"), "")
        self.assertEqual(sanitize_proactive("你的 sk-abc 密钥"), "")

    def test_assets_complete(self):
        from app.animations import STATES
        from app.utils import ANIM_DIR, ANIM_HD_DIR, ASSETS_DIR
        for s in STATES:
            self.assertTrue((ANIM_DIR / f"{s}.gif").exists(), f"缺 {s}.gif")
            self.assertTrue((ANIM_HD_DIR / f"{s}.gif").exists(), f"缺 hd/{s}.gif")
        self.assertTrue((ASSETS_DIR / "poses" / "pose_rest.png").exists())
        # 爬行朝向镜像素材（向右行进使用）
        self.assertTrue((ANIM_DIR / "crawl_r.gif").exists(), "缺 crawl_r.gif")
        self.assertTrue((ANIM_HD_DIR / "crawl_r.gif").exists(), "缺 hd/crawl_r.gif")
        self.assertNotEqual((ANIM_DIR / "crawl.gif").read_bytes(),
                            (ANIM_DIR / "crawl_r.gif").read_bytes())

    def test_animations_frame_counts(self):
        from PIL import Image, ImageSequence
        from app.animations import STATES
        from app.utils import ANIM_DIR, ANIM_HD_DIR
        for s in STATES:
            with Image.open(ANIM_HD_DIR / f"{s}.gif") as im:
                self.assertEqual(im.n_frames, 60, f"hd/{s}.gif 应为 60 帧")
            with Image.open(ANIM_DIR / f"{s}.gif") as im:
                self.assertEqual(im.n_frames, 30, f"{s}.gif 应为 30 帧")
        # 两套总周期一致、且各状态总时长符合基准（节奏不变）
        import tools.gen_assets_from_image as gen
        for s, (n, dur, _m) in gen.STATES.items():
            total = n * dur
            for d in (ANIM_DIR, ANIM_HD_DIR):
                with Image.open(d / f"{s}.gif") as im:
                    durs = [f.info.get("duration", 0) for f in ImageSequence.Iterator(im)]
                self.assertAlmostEqual(sum(durs), total, delta=30,
                                       msg=f"{d.name}/{s}.gif 总时长 {sum(durs)} != {total}")

    def test_anim_modes_switch(self):
        from app.animations import ANIM_MODES, normalize_anim_mode
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtGui import QMovie
        from app.utils import ANIM_DIR, ANIM_HD_DIR
        self.assertEqual(set(ANIM_MODES), {"hd", "perf"})
        self.assertEqual(normalize_anim_mode("perf"), "perf")
        self.assertEqual(normalize_anim_mode("anything"), "hd")
        # 两套素材都能被 QMovie 正常解析
        for d in (ANIM_DIR, ANIM_HD_DIR):
            mv = QMovie(str(d / "idle.gif"))
            self.assertTrue(mv.isValid(), f"{d}/idle.gif 无法加载")

    def test_behavior_config_keys(self):
        from app.utils import DEFAULT_CONFIG
        self.assertIn("opacity", DEFAULT_CONFIG["pet"])
        self.assertIn("crawl", DEFAULT_CONFIG["pet"])
        self.assertIn("quiet_hours", DEFAULT_CONFIG["persona"])
        self.assertIn("active_hours", DEFAULT_CONFIG["focus"])
        self.assertEqual(DEFAULT_CONFIG["pet"].get("anim_mode"), "hd")
        self.assertIn("manual_seconds", DEFAULT_CONFIG["pet"]["crawl"])
        self.assertGreater(float(DEFAULT_CONFIG["pet"]["crawl"]["manual_seconds"]), 0)
        self.assertEqual(int(DEFAULT_CONFIG["ui"]["chat_autoclose_seconds"]), 30)

    def test_focus_simulation(self):
        import os
        from app.settings import match_focus_processes, simulate_focus_check
        from app.utils import DEFAULT_CONFIG
        # 默认名单包含 Edge
        self.assertIn("msedge.exe", DEFAULT_CONFIG["focus"]["block_list"])
        # 纯匹配逻辑（不区分大小写 / 允许完整路径）
        self.assertEqual(match_focus_processes(["steam.exe"], ["Steam.exe", "chrome.exe"]),
                         [("Steam.exe", "steam.exe")])
        self.assertEqual(match_focus_processes(["msedge.exe"], ["C:////Program Files////msedge.exe"]),
                         [("C:////Program Files////msedge.exe", "msedge.exe")])
        self.assertEqual(match_focus_processes(["steam.exe"], ["chrome.exe", "explorer.exe"]), [])
        # 真实扫描：用当前 Python 进程自身作为名单项，必定命中
        me = os.path.basename(sys.executable)
        ok, msg, proc, hit = simulate_focus_check(
            {"focus": {"enabled": True, "block_list": [me], "active_hours": ""}})
        self.assertTrue(ok, msg)
        self.assertEqual(hit.lower(), me.lower())
        self.assertTrue(proc)
        # 打开的应用里没有对应进程时不应假命中
        ok_none, *_ = simulate_focus_check(
            {"focus": {"enabled": True, "block_list": ["no-such-app-xyz.exe"],
                       "active_hours": ""}})
        self.assertFalse(ok_none)
        # 关闭 / 空名单 / 时段外 都不应命中
        ok_off, *_ = simulate_focus_check(
            {"focus": {"enabled": False, "block_list": ["steam.exe"]}})
        ok_empty, *_ = simulate_focus_check(
            {"focus": {"enabled": True, "block_list": ["  "]}})
        _h = (datetime.now().hour + 5) % 24
        ok_outside, msg_outside, *_ = simulate_focus_check(
            {"focus": {"enabled": True, "block_list": [me],
                       "active_hours": f"{_h:02d}:00-{_h:02d}:30"}})
        self.assertFalse(ok_off)
        self.assertFalse(ok_empty)
        # 时段外仍会照常扫描并返回命中，但在说明里明确提示正式运行不会提醒
        self.assertTrue(ok_outside, msg_outside)
        self.assertIn("不在监督时段", msg_outside)

if __name__ == "__main__":
    unittest.main(verbosity=2)
