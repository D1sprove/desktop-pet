"""API 接入设置窗口（API Key / Base URL / 模型 / 人格）。

入口：宠物右键菜单「⚙️ 设置」或托盘菜单。
保存规则：Key 写入项目根目录 .env（DEEPSEEK_API_KEY=...），
其余写入 config.yaml；config.yaml 里的 api_key 留空时自动用 .env。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QThread, Signal, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QProgressBar, QPushButton,
                               QScrollArea, QSlider, QSpinBox, QTextEdit,
                               QVBoxLayout, QWidget)

from app.chat import DeepSeekClient
from app.utils import ROOT_DIR, load_config, save_config

ENV_FILE = ROOT_DIR / ".env"


def running_process_names() -> list[str]:
    """当前系统正在运行的进程名（去重、按字母排序）。"""
    try:
        import psutil
    except Exception:
        return []
    names = set()
    for proc in psutil.process_iter(["name"]):
        try:
            nm = (proc.info.get("name") or "").strip()
        except Exception:
            continue
        if nm:
            names.add(nm)
    return sorted(names, key=lambda x: x.lower())


def match_focus_processes(block_list, running_names) -> list[tuple[str, str]]:
    """返回命中的 (运行中的进程名, 名单项) 列表。"""
    rules = [str(x).strip().lower() for x in (block_list or []) if str(x).strip()]
    hits: dict[str, str] = {}
    for raw in running_names or []:
        nm = str(raw).strip()
        if not nm:
            continue
        low = nm.lower()
        for r in rules:
            if low == r or low.endswith("\\" + r) or low.endswith("/" + r):
                hits.setdefault(nm, r)
                break
    return sorted(hits.items(), key=lambda kv: kv[1])


def simulate_focus_check(cfg: dict) -> tuple[bool, str, str, str]:
    """按当前配置检查**当前真正在运行的应用**是否命中监督名单。

    返回 (是否命中, 说明文字, 命中的进程名, 命中的名单项)。
    不再用名单第一项假装命中：没命中就明确告知，便于确认配置和当前软件状态。
    """
    from app.persona import in_quiet_hours

    f = cfg.get("focus", {}) or {}
    if not f.get("enabled", True):
        return False, "自律监督现在是关闭的，请先勾选「抓到娱乐软件时提醒」。", "", ""
    names = [str(x).strip() for x in (f.get("block_list") or []) if str(x).strip()]
    if not names:
        return False, "监督名单是空的，请先填至少一个进程名（例如 steam.exe）。", "", ""
    hours = str(f.get("active_hours") or "").strip()
    out_of_hours = bool(hours and not in_quiet_hours(hours))
    hour_note = (f"\n\n注意：现在不在监督时段（{hours}）内，正式运行时即使命中也不会提醒；"
                 "本次测试仍会给你预览一次。可清空时段表示全天监督。" if out_of_hours else "")

    running = running_process_names()
    hits = match_focus_processes(names, running)
    if hits:
        shown = "\n".join(f"  · {proc}（命中规则 {rule}）" for proc, rule in hits[:8])
        more = f"\n  … 还有 {len(hits) - 8} 个" if len(hits) > 8 else ""
        msg = (f"已扫描当前打开的 {len(running)} 个进程，命中监督名单 {len(hits)} 个：\n"
               f"{shown}{more}\n\n"
               "实际运行时桌宠会立刻弹提醒；已让桌宠模拟提醒一次，可在下方看到效果。"
               + hour_note)
        return True, msg, hits[0][0], hits[0][1]

    listed = "、".join(names[:10]) + (" 等" if len(names) > 10 else "")
    msg = (f"已扫描当前打开的 {len(running)} 个进程，没有命中监督名单。\n"
           f"名单：{listed}\n"
           "请先打开名单里的软件（如 Edge、Steam）再点测试，或检查进程名是否填写正确。"
           + hour_note)
    return False, msg, "", ""


class _TestWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg

    def run(self):
        try:
            client = DeepSeekClient(self.cfg)
            text = client.chat_sync(
                [{"role": "user", "content": "只回复两个字：收到"}],
                model_role="flash", temperature=0.1, max_tokens=16, stream=False)
            self.done.emit(True, (text or "").strip()[:40] or "连接成功")
        except Exception as e:
            self.done.emit(False, str(e)[:200])


class _WheelScrollGuard(QObject):
    """设置页里的数值控件不响应滚轮改值：把滚轮转交给外层滚动区域翻页。

    QComboBox / QSpinBox / QSlider 默认在获得焦点时滚轮会直接改选项或数值，
    翻设置页时鼠标经过它们很容易误改，所以统一拦截并改为滚动页面。
    """

    def __init__(self, scroll_area, parent=None):
        super().__init__(parent)
        self._scroll = scroll_area

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel:
            dy = event.angleDelta().y() or event.pixelDelta().y()
            if dy:
                sb = self._scroll.verticalScrollBar()
                sb.setValue(sb.value() - int(round(dy * 0.5)))
            return True
        return False


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None, focus_tester=None):
        super().__init__(parent)
        self.cfg = cfg
        self.focus_tester = focus_tester
        self.setWindowTitle("桌宠设置 · API 接入")
        self.setMinimumWidth(460)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(
            "QDialog{background:#f4f7fc;}"
            "QLabel{color:#1e2733;}"
            "QLineEdit,QComboBox{padding:8px;border:1px solid #c9d8ee;"
            "border-radius:8px;background:#ffffff;color:#1e2733;}"
            "QPushButton{padding:8px 16px;border-radius:8px;"
            "border:1px solid #c9d8ee;background:#ffffff;color:#1e2733;}"
            "QPushButton:hover{background:#eef4ff;}"
            "QPushButton#primary{background:#7FB2FF;color:#ffffff;border:none;}")

        api = cfg["api"]
        self.edit_key = QLineEdit(api.get("api_key", ""))
        self.edit_key.setEchoMode(QLineEdit.Password)
        self.edit_key.setPlaceholderText("sk-xxxxxxxxxxxxxxxx（填入后自动写入 .env）")

        self.edit_url = QLineEdit(api.get("base_url", "https://api.deepseek.com"))
        self.edit_flash = QLineEdit(api.get("flash_model", "deepseek-flash"))
        self.edit_pro = QLineEdit(api.get("pro_model", "deepseek-flash"))

        self.combo_thinking = QComboBox()
        for label, value in (("关闭思考（最快）", "disabled"),
                             ("低强度 low", "low"),
                             ("高强度 high", "high"),
                             ("最高 max", "max")):
            self.combo_thinking.addItem(label, value)
        self.combo_thinking.setCurrentIndex(max(
            0, self.combo_thinking.findData(str(api.get("thinking", "disabled")).lower())))

        self.combo_persona = QComboBox()
        for k, v in cfg["personality"]["presets"].items():
            self.combo_persona.addItem(v.get("name", k), k)
        self.combo_persona.setCurrentIndex(
            max(0, self.combo_persona.findData(cfg["personality"]["active"])))

        form = QFormLayout()
        form.setSpacing(10)
        form.addRow("API Key", self.edit_key)
        form.addRow("接口地址", self.edit_url)
        form.addRow("闲聊模型（flash）", self.edit_flash)
        form.addRow("总结模型（pro）", self.edit_pro)
        form.addRow("思考强度", self.combo_thinking)
        form.addRow("人格", self.combo_persona)

        focus = cfg.get("focus", {})
        self.chk_focus = QCheckBox("抓到娱乐软件时提醒「现在不是娱乐时间哦」")
        self.chk_focus.setChecked(bool(focus.get("enabled", True)))
        self.edit_block = QTextEdit()
        self.edit_block.setFixedHeight(86)
        self.edit_block.setPlaceholderText("每行一个进程名，例如 steam.exe")
        self.edit_block.setPlainText("\n".join(focus.get("block_list") or []))
        self.edit_hours = QLineEdit(str(focus.get("active_hours", "08:00-23:00")))
        self.edit_hours.setPlaceholderText("如 08:00-23:00，留空表示全天")
        focus_box = QGroupBox("🛡️ 自律监督名单")
        fb = QVBoxLayout(focus_box)
        fb.setSpacing(8)
        fb.addWidget(self.chk_focus)
        fb.addWidget(QLabel("监督名单（进程名，一行一个）："))
        fb.addWidget(self.edit_block)
        fh = QHBoxLayout()
        fh.addWidget(QLabel("监督时段："))
        fh.addWidget(self.edit_hours)
        fb.addLayout(fh)
        self.btn_test_focus = QPushButton("🧪 测试监督提醒（检测当前打开的应用）")
        self.btn_test_focus.setToolTip(
            "扫描当前正在运行的应用，看是否有命中上面名单的（按当前表单的设置）。\n"
            "有命中时会让桌宠真的弹一次「现在不是娱乐时间哦」提醒；\n"
            "没命中会提示，并列出正在扫描的名单方便确认。")
        self.btn_test_focus.clicked.connect(self.test_focus)
        fb.addWidget(self.btn_test_focus)

        # 外观与行为：把原本只能手改 config.yaml 的开关全部搬进界面
        pc = cfg.get("pet", {})
        crawl = pc.get("crawl", {})
        persona = cfg.get("persona", {})
        opacity_pct = int(round(float(pc.get("opacity", 1.0)) * 100))
        self.sld_opacity = QSlider(Qt.Horizontal)
        self.sld_opacity.setRange(40, 100)
        self.sld_opacity.setValue(opacity_pct)
        self.lbl_opacity = QLabel(f"{opacity_pct}%")
        self.sld_opacity.valueChanged.connect(
            lambda v: self.lbl_opacity.setText(f"{v}%"))
        op_row = QHBoxLayout()
        op_row.addWidget(self.sld_opacity, 1)
        op_row.addWidget(self.lbl_opacity)

        self.spin_idle_fps = QSpinBox()
        self.spin_idle_fps.setRange(1, 60)
        self.spin_idle_fps.setValue(int(pc.get("idle_fps", 60)))
        self.spin_active_fps = QSpinBox()
        self.spin_active_fps.setRange(1, 60)
        self.spin_active_fps.setValue(int(pc.get("active_fps", 60)))
        for _sp in (self.spin_idle_fps, self.spin_active_fps):
            _sp.setSuffix(" fps")
            _sp.setToolTip(
                "播放帧率上限：默认 60，按素材自身节奏全速播放\n"
                "（精致模式 60 帧素材、性能模式 30 帧素材）。\n"
                "调低会按比例放慢动画，更省电、也更安静。")
        fps_row = QHBoxLayout()
        fps_row.addWidget(QLabel("待机帧率"))
        fps_row.addWidget(self.spin_idle_fps)
        fps_row.addSpacing(12)
        fps_row.addWidget(QLabel("互动帧率"))
        fps_row.addWidget(self.spin_active_fps)
        fps_row.addStretch(1)

        self.chk_passthrough = QCheckBox("空白区域鼠标穿透（透明区域不挡下面的窗口）")
        self.chk_passthrough.setChecked(bool(pc.get("mouse_transparent", True)))
        self.chk_passthrough.setToolTip(
            "开启：只有角色立绘本体会接收鼠标，窗口四周的透明空白「漏」给后面的窗口，\n"
            "不会挡住底下网页/软件的点击。关掉：整个矩形窗口都算桌宠，\n"
            "透明空白处点不到后面的内容（但更容易点中它）。")

        ui_cfg = cfg.get("ui", {})
        self.spin_chat_autoclose = QSpinBox()
        self.spin_chat_autoclose.setRange(5, 300)
        self.spin_chat_autoclose.setSuffix(" 秒")
        self.spin_chat_autoclose.setValue(int(ui_cfg.get("chat_autoclose_seconds", 30)))
        self.spin_chat_autoclose.setToolTip(
            "聊天输入框弹出后，超过这个时间没有输入就自动收起；\n"
            "打字过程中会重新计时，不会打断输入。")
        autoclose_row = QHBoxLayout()
        autoclose_row.addWidget(QLabel("聊天输入框无操作自动收起"))
        autoclose_row.addStretch(1)
        autoclose_row.addWidget(self.spin_chat_autoclose)

        # 动画质量：精致模式 60 帧 / 性能模式 30 帧
        self.combo_anim = QComboBox()
        self.combo_anim.addItem("精致模式（60 帧，更顺滑细腻）", "hd")
        self.combo_anim.addItem("性能模式（30 帧，更省资源）", "perf")
        _anim_idx = self.combo_anim.findData(str(pc.get("anim_mode", "hd")).lower())
        self.combo_anim.setCurrentIndex(_anim_idx if _anim_idx >= 0 else 0)
        anim_row = QHBoxLayout()
        anim_row.addWidget(QLabel("动画质量"))
        anim_row.addWidget(self.combo_anim, 1)

        self.chk_crawl = QCheckBox("闲置时沿屏幕边缘缓慢爬行")
        self.chk_crawl.setChecked(bool(crawl.get("enabled", True)))
        self.spin_crawl_idle = QSpinBox()
        self.spin_crawl_idle.setRange(1, 60)
        self.spin_crawl_idle.setValue(int(crawl.get("idle_minutes", 5)))
        crawl_row = QHBoxLayout()
        crawl_row.addWidget(self.chk_crawl)
        crawl_row.addStretch(1)
        crawl_row.addWidget(QLabel("空闲"))
        crawl_row.addWidget(self.spin_crawl_idle)
        crawl_row.addWidget(QLabel("分钟"))

        self.chk_proactive = QCheckBox("轻度空闲时主动关心一句")
        self.chk_proactive.setChecked(bool(persona.get("proactive", True)))
        self.spin_proactive = QSpinBox()
        self.spin_proactive.setRange(5, 120)
        self.spin_proactive.setValue(int(persona.get("proactive_interval_minutes", 25)))
        pro_row = QHBoxLayout()
        pro_row.addWidget(self.chk_proactive)
        pro_row.addStretch(1)
        pro_row.addWidget(QLabel("间隔"))
        pro_row.addWidget(self.spin_proactive)
        pro_row.addWidget(QLabel("分钟"))

        self.edit_quiet = QLineEdit(str(persona.get("quiet_hours", "23:00-07:00")))
        quiet_row = QHBoxLayout()
        quiet_row.addWidget(QLabel("安静时段（不打扰）"))
        quiet_row.addWidget(self.edit_quiet)

        appearance_box = QGroupBox("🎨 外观与行为")
        ab = QVBoxLayout(appearance_box)
        ab.setSpacing(8)
        ab.addWidget(QLabel("不透明度："))
        ab.addLayout(op_row)
        ab.addLayout(anim_row)
        ab.addLayout(fps_row)
        ab.addLayout(autoclose_row)
        ab.addWidget(self.chk_passthrough)
        ab.addLayout(crawl_row)
        ab.addLayout(pro_row)
        ab.addLayout(quiet_row)

        self.btn_test = QPushButton("测试连接")
        self.btn_test.clicked.connect(self.test_connection)
        self.btn_save = QPushButton("保存并应用")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self.save)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        self.tip = QLabel("Key 保存在项目根目录 .env，聊天记录等数据都在本地 data/pet.db。")
        self.tip.setWordWrap(True)
        self.tip.setStyleSheet("color:#8a97ab;font-size:11px;")

        row = QHBoxLayout()
        row.addWidget(self.btn_test)
        row.addStretch(1)
        row.addWidget(btn_cancel)
        row.addWidget(self.btn_save)

        content = QWidget()
        cb = QVBoxLayout(content)
        cb.setContentsMargins(0, 0, 0, 0)
        cb.setSpacing(10)
        cb.addLayout(form)
        cb.addWidget(focus_box)
        cb.addWidget(appearance_box)
        cb.addWidget(self.progress)
        cb.addWidget(self.tip)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(content)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)
        lay.addWidget(scroll, 1)
        lay.addLayout(row)

        # 滚轮只翻设置页，不顺手改数值 / 下拉选项（避免误调整）
        self._wheel_guard = _WheelScrollGuard(scroll, self)
        for w in (self.combo_thinking, self.combo_persona, self.combo_anim,
                  self.sld_opacity, self.spin_idle_fps, self.spin_active_fps,
                  self.spin_crawl_idle, self.spin_proactive,
                  self.spin_chat_autoclose):
            w.setFocusPolicy(Qt.StrongFocus)
            w.installEventFilter(self._wheel_guard)

        self._worker = None

    # ---------------------------------------------------------- 测试
    def test_connection(self):
        key = self.edit_key.text().strip()
        if not key:
            QMessageBox.warning(self, "缺少 Key", "请先填入 API Key 再测试。")
            return
        cfg = self._build_cfg()
        self.btn_test.setEnabled(False)
        self.progress.show()
        self._worker = _TestWorker(cfg, self)
        self._worker.done.connect(self._on_tested)
        self._worker.start()

    def _on_tested(self, ok: bool, msg: str):
        self.btn_test.setEnabled(True)
        self.progress.hide()
        if ok:
            QMessageBox.information(self, "连接成功",
                                    f"DeepSeek 返回：{msg}\n\n点击「保存并应用」生效。")
        else:
            QMessageBox.critical(self, "连接失败", msg)

    def test_focus(self):
        cfg = self._build_cfg()
        tester = self.focus_tester or simulate_focus_check
        try:
            ok, msg, *_ = tester(cfg)
        except Exception as e:
            ok, msg = False, f"测试失败：{e}"
        if ok:
            QMessageBox.information(self, "测试监督提醒", msg)
        else:
            QMessageBox.warning(self, "测试监督提醒", msg)

    # ---------------------------------------------------------- 保存
    def _build_cfg(self) -> dict:
        import copy
        cfg = copy.deepcopy(self.cfg)
        cfg["api"]["api_key"] = self.edit_key.text().strip()
        cfg["api"]["base_url"] = self.edit_url.text().strip() or "https://api.deepseek.com"
        cfg["api"]["flash_model"] = self.edit_flash.text().strip() or "deepseek-flash"
        cfg["api"]["pro_model"] = self.edit_pro.text().strip() or "deepseek-flash"
        cfg["api"]["thinking"] = self.combo_thinking.currentData() or "disabled"
        cfg["personality"]["active"] = self.combo_persona.currentData()
        cfg.setdefault("focus", {})["enabled"] = self.chk_focus.isChecked()
        cfg["focus"]["block_list"] = [
            line.strip().lower() for line in
            self.edit_block.toPlainText().splitlines() if line.strip()]
        cfg["focus"]["active_hours"] = self.edit_hours.text().strip()
        pc = cfg.setdefault("pet", {})
        pc["opacity"] = round(self.sld_opacity.value() / 100.0, 2)
        pc["idle_fps"] = self.spin_idle_fps.value()
        pc["active_fps"] = self.spin_active_fps.value()
        pc["anim_mode"] = self.combo_anim.currentData() or "hd"
        pc["mouse_transparent"] = self.chk_passthrough.isChecked()
        cr = pc.setdefault("crawl", {})
        cr["enabled"] = self.chk_crawl.isChecked()
        cr["idle_minutes"] = self.spin_crawl_idle.value()
        pr = cfg.setdefault("persona", {})
        pr["proactive"] = self.chk_proactive.isChecked()
        pr["proactive_interval_minutes"] = self.spin_proactive.value()
        pr["quiet_hours"] = self.edit_quiet.text().strip() or "23:00-07:00"
        cfg.setdefault("ui", {})["chat_autoclose_seconds"] = int(
            self.spin_chat_autoclose.value())
        return cfg

    def save(self):
        cfg = self._build_cfg()
        key = cfg["api"]["api_key"]

        # 1) Key 写 .env
        try:
            write_env_key(key)
        except Exception as e:
            QMessageBox.warning(self, "写入 .env 失败", str(e))

        # 2) 其余写 config.yaml（api_key 留空，优先读 .env）
        self.cfg["api"]["api_key"] = ""
        self.cfg["api"]["base_url"] = cfg["api"]["base_url"]
        self.cfg["api"]["flash_model"] = cfg["api"]["flash_model"]
        self.cfg["api"]["pro_model"] = cfg["api"]["pro_model"]
        self.cfg["api"]["thinking"] = cfg["api"]["thinking"]
        self.cfg["personality"]["active"] = cfg["personality"]["active"]
        self.cfg["focus"] = cfg["focus"]
        self.cfg["pet"] = cfg["pet"]
        self.cfg["persona"] = cfg["persona"]
        self.cfg.setdefault("ui", {}).update(cfg.get("ui", {}))
        save_config(self.cfg)

        # 3) 重新加载环境变量，让当前进程立刻生效
        try:
            from dotenv import load_dotenv
            load_dotenv(ENV_FILE, override=True)
            import os
            if key:
                os.environ["DEEPSEEK_API_KEY"] = key
        except Exception:
            pass
        fresh = load_config()
        if not fresh["api"]["api_key"] and key:
            fresh["api"]["api_key"] = key
        self.saved_cfg = fresh
        self.accept()

    @staticmethod
    def has_key() -> bool:
        return bool(load_config()["api"].get("api_key"))


def env_status_text() -> str:
    """给面板/气泡用的 Key 状态说明。"""
    cfg = load_config()
    if cfg["api"].get("api_key"):
        return f"已配置 Key（{cfg['api']['flash_model']}）"
    return "未配置 Key：右键宠物 → ⚙️ 设置"


def write_env_key(key: str) -> Path:
    """把 Key 写入 .env（保留其他变量），并刷新当前进程环境变量。"""
    import os
    lines = []
    if ENV_FILE.exists():
        lines = [l for l in ENV_FILE.read_text(encoding="utf-8").splitlines()
                 if not l.startswith("DEEPSEEK_API_KEY")]
    if key:
        lines.append(f"DEEPSEEK_API_KEY={key}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ["DEEPSEEK_API_KEY"] = key
    return ENV_FILE
