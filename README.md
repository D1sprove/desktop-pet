# 桌面桌宠 Agent（Desktop Pet Agent）

一只住在桌面右下角的桌宠：**DeepSeek 流式对话 + 多人格 + 长期记忆 + 12 状态动画 + 聊天记录回看 + 戳一戳互动 + 闲置/一键爬行 + 自律监督 + 休息模式 + 主动关心 + 电脑使用时长统计 + 课表提醒 + 自定义提醒 + 番茄钟**。

> 技术栈：Python 3.10+ / PySide6 / openai 兼容 SDK(DeepSeek) / psutil / pynput / APScheduler / PyYAML / SQLite(WAL)

> 🎨 **项目介绍页**：用浏览器打开仓库里的 [`intro.html`](intro.html)（页面自包含样式，直接引用 `assets/animations/hd/*.gif`），可交互预览 12 种动画状态、功能亮点、快速开始与架构说明。

---

## 一、快速开始

```bash
# 1. 安装依赖（建议 venv）
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt

# 2. 配置 API Key（三种方式任选其一，效果一样）
#   a) 图形界面：启动后右键宠物 →「⚙️ 设置」→ 填 Key → 可先点"测试连接"
#   b) 命令行  ：python main.py --set-key sk-你的key
#   c) 手动编辑：复制 .env.example 为 .env，填 DEEPSEEK_API_KEY=sk-你的key

# 3. 启动（Windows 推荐直接双击 start.bat：用 pythonw 静默启动，不弹 cmd 黑框）
python main.py
```

> Windows 下双击 `start.bat` 会用 `pythonw` 无窗口启动，隐藏控制台；日志照常写入 `data/app.log`。
> 想在命令行里看输出就运行 `python main.py`；若启动方式带出黑框，可用 `set PET_HIDE_CONSOLE=1` 后启动自动隐藏（`set PET_KEEP_CONSOLE=1` 可保留控制台）。

素材已随仓库提供（12 个 GIF + 角色立绘），无需先运行生成脚本；想换形象见第五节。

启动后宠物出现在桌面右下角：**左键短按** 戳一戳、**左键按住** 拖拽移动、**双击** 打开数据面板、**右键** 弹出菜单，**托盘图标** 常驻。

### 其他入口

| 命令 | 说明 |
|---|---|
| `python main.py --selftest` | 无 GUI 自检：配置 / 数据库 / 记忆 / 采集 / 课表 / 番茄钟 / 12 状态素材 / 密钥安全 |
| `python main.py --bench 40` | 进程内实测 CPU / 内存（验收标准：CPU < 5%，内存 < 200MB） |
| `python main.py --smoke 8` | 离屏冒烟测试，运行 N 秒自动退出 |
| `python main.py --set-key sk-xxx` | 命令行把 Key 写入 .env 并退出 |
| `python -m unittest discover -s tests` | 22 项离线逻辑测试（不需要 API Key） |
| `python tools/screenshot.py` | 生成 `assets/preview_*.png` 预览图 |

实测结果（本机，offscreen 模式）：**CPU 平均 1.36%（单核口径 0.04%），内存峰值 70.4 MB，均达标**。

---

## 二、功能清单

| 模块 | 文件 | 功能 |
|---|---|---|
| 脚手架/配置 | `main.py` `app/utils.py` | config.yaml 加载（含 .env）、SQLite WAL 初始化、滚动日志；保存时自动剥离 API Key 与废弃顶层键 |
| API 接入设置 | `app/settings.py` | 图形化填 API Key / 接口地址 / flash·pro 模型 / 思考强度 / 人格；一键"测试连接"；自律监督名单编辑 + 「🧪 测试监督提醒」（直接扫描并检测当前打开的应用是否命中名单）；外观与行为（不透明度、动画质量、帧率、聊天框自动收起秒数、鼠标穿透、爬行、主动关心、安静时段）；设置页内滚轮只滚动页面，不会误改数值/下拉选项 |
| 宠物窗口 | `app/pet_window.py` | 无边框/透明/置顶/不进任务栏；Alpha 遮罩实现"空白区域鼠标穿透"；拖拽 + 位置记忆；托盘菜单；独立气泡窗口（支持流式追加）；圆角多行自适应聊天卡片（无操作 30 秒自动收起，打字自动重新计时） |
| 流式对话 | `app/chat.py` | openai 兼容封装 DeepSeek；QThread 流式输出 → 气泡逐字显示；flash 闲聊 / pro 摘要；离线兜底回复 |
| 人格与上下文 | `app/chat.py` `config.yaml` | 内置 活泼/毒舌/学霸 三套 system prompt；上下文按 token 预算截断，超阈值用 pro 模型摘要压缩并持久化 |
| 长期记忆 | `app/memory.py` | 记忆表（偏好/事实/禁忌）；每 N 轮后台交给 pro 模型抽取偏好；新对话按关键词召回记忆拼入 system |
| 聊天记录 | `app/chat.py` `app/panel.py` | 全量对话存本地 SQLite，上下文压缩不删历史；面板按日期/角色/关键词筛选，支持 JSON / Markdown 导出与清空当前会话 |
| 动画状态机 | `app/animations.py` | 12 状态：`idle / thinking / speaking / happy / remind / working / break / sleep / crawl / shy / warn / rest`；专用姿势 GIF + 呼吸/爬行/害羞等动作；待机降帧；休息与爬行不被瞌睡覆盖；**双动画质量模式**：精致模式（60 帧，默认）/ 性能模式（30 帧，省资源），两套总周期一致、动作节奏不变，缺失自动回落 |
| 戳一戳 | `app/pet_window.py` `main.py` | 左键短按（非拖拽）视为戳一戳，3 秒内连点 1/2/3+ 有不同害羞/开心反应；休息模式下只回「嘘…正在休息呢」 |
| 爬行（闲置 + 一键） | `app/pet_window.py` `app/animations.py` | 键鼠空闲超阈值后沿屏幕底边（或右边）慢速爬行，一有操作立即停止；右键 / 托盘 / 数据面板的「🐾 现在爬一会儿」可一键立即爬 20 秒（`pet.crawl.manual_seconds` 可调），再点一次或左键戳一下停止；朝向跟随行进方向自动镜像（`crawl_r.gif`），动作带重心摇摆与前探起伏 |
| 自律监督 | `app/focus.py` | 抓到前台运行娱乐软件（可编辑进程名单与监督时段）时切「认真提醒」立绘 + 气泡/托盘提示；带冷却避免刷屏；休息模式下暂停 |
| 休息模式 | `app/pet_window.py` | 右键 / 面板「🌙 休息模式」切换专用「侧躺盖鲸鱼星空被子」睡觉立绘与呼吸动画，同时暂停爬行、主动关心、自律监督 |
| 主动关心（轻量数字人格） | `app/persona.py` | 人格卡 `assets/persona.md` 可独立编辑；轻度空闲时按上下文主动关心一句；安静时段 / 专注 / 长时间离开 / 输出安全闸门 |
| 使用时长采集 | `app/collector.py` | psutil 采前台进程/CPU/内存 + ctypes 取前台窗口标题 + pynput 键鼠活跃判定；按 浏览器/IDE/游戏/办公/聊天 分类；默认 10s 采样、攒 12 条批量写库 |
| 数据面板 | `app/panel.py` | 今日活跃时长、应用占比环形图（QPainter 手绘）、token 用量、实时状态、最近记忆、今日课表、番茄钟日志、自定义提醒增删；CSV/JSON 导出 |
| 课表提醒 | `app/schedule_manager.py` | `data/courses.json` 导入（支持周次 `1-16` / `1,3,5`）；每分钟检查下节课，提前 15 分钟气泡 + 系统通知 |
| 番茄钟/提醒 | `app/pomodoro.py` `app/schedule_manager.py` | 25/5 分钟循环、4 轮长休、暂停/跳过、日志入库；通用提醒支持每日定时与 N 分钟后，可在面板直接增删 |
| 优化收尾 | 全局 | 所有重活在子线程（QThread / APScheduler / pynput），UI 只通过信号刷新；SQLite WAL + 批量写；自检与单测 |

---

## 三、配置说明（config.yaml）

```yaml
api:
  base_url: "https://api.deepseek.com"
  api_key_env: "DEEPSEEK_API_KEY"   # key 存 .env，不进代码
  flash_model: "deepseek-flash"     # 闲聊：最快档（DeepSeek V4.1 Flash）
  pro_model: "deepseek-flash"       # 摘要/抽取：同样走快速档
  thinking: "disabled"              # 思考强度：disabled(最快) / low / high / max

personality:
  active: "lively"                  # lively / tsundere / scholar，也可自己加

pet:
  idle_fps: 60                      # 待机帧率上限（默认全速；调低可减速省电）
  active_fps: 60                    # 互动帧率上限
  anim_mode: hd                     # hd=精致模式(60帧) / perf=性能模式(30帧)
  sleep_after_minutes: 30           # 无操作切瞌睡
  mouse_transparent: true           # 空白区域鼠标穿透
  opacity: 1.0                      # 不透明度 0.4 ~ 1.0
  crawl: { enabled: true, idle_minutes: 5, speed: 14, zone: bottom, margin: 8, manual_seconds: 20 }

persona:                            # 轻量数字人格
  card_file: "assets/persona.md"    # 人格卡，可直接编辑
  proactive: true                   # 轻度空闲主动关心
  proactive_interval_minutes: 25
  quiet_hours: "23:00-07:00"

focus:                              # 自律监督
  enabled: true
  block_list: ["steam.exe", "bilibili.exe", ...]   # 进程名，一行一个，可在设置里改
  cooldown_minutes: 5
  active_hours: "08:00-23:00"

ui: { bubble_duration_ms: 9000, chat_autoclose_seconds: 30 }   # 聊天输入框无操作自动收起（秒）
collector: { interval_seconds: 10, batch_size: 12, idle_threshold_seconds: 120 }
schedule:  { remind_before_minutes: 15 }
pomodoro:  { work_minutes: 25, break_minutes: 5, cycles_before_long_break: 4 }
memory:    { summarize_every_turns: 16, recall_limit: 8 }
```

以上外观与行为、自律名单、主动关心大部分都能在「⚙️ 设置」里直接改并立即生效，无需手改 YAML。

**隐私**：聊天记录、记忆、使用记录全部存本地 `data/pet.db`，不上传任何数据；唯一出网请求是调用 DeepSeek 对话接口。API Key 只存 `.env`（被 git 忽略），`config.yaml` 中 `api_key` 恒为空。

---

## 四、目录结构

```
desktop-pet-agent/
├── main.py                  # 入口（装配所有模块 + --selftest/--bench/--smoke/--set-key）
├── start.bat                # Windows 双击启动
├── config.yaml              # 主配置（不含真实 Key）
├── .env.example             # API Key 模板
├── requirements.txt
├── README.md
├── app/
│   ├── pet_window.py        # 宠物窗口 / 气泡 / 聊天输入框 / 托盘 / 戳一戳 / 爬行 / 休息
│   ├── chat.py              # DeepSeek 客户端 + 会话上下文 + 流式线程 + 聊天记录查询
│   ├── memory.py            # 记忆存储 / 关键词召回 / 异步偏好抽取
│   ├── collector.py         # 使用时长采集 + 统计查询
│   ├── panel.py             # 数据面板（概览/聊天记录/记忆/课表/番茄钟提醒/导出）
│   ├── settings.py          # 设置面板（API / 自律名单 / 外观与行为）
│   ├── focus.py             # 自律监督
│   ├── persona.py           # 人格卡 / 主动关心调度 / 安全闸门
│   ├── schedule_manager.py  # 课表 + 课前提醒 + 通用提醒
│   ├── pomodoro.py          # 番茄钟
│   ├── animations.py        # 12 状态动画状态机
│   └── utils.py             # 配置 / 日志 / SQLite / token 估算
├── assets/
│   ├── animations/*.gif     # 性能模式：12 个状态动画（原帧数）
│   ├── animations/hd/*.gif  # 精致模式：12 个状态动画（统一 60 帧，总周期一致）
│   ├── poses/*.png          # 透明姿势立绘（blink/wave/crawl_a/crawl_b/shy/warn/rest）
│   ├── persona.md           # 数字人格卡
│   └── icons/tray.png
├── data/                    # 运行时生成（不上传）
│   ├── pet.db               # SQLite（WAL）
│   ├── courses.json         # 课表
│   └── app.log
├── tools/                   # gen_assets / gen_assets_from_image / bench / screenshot
└── tests/test_offline.py    # 离线单测（22 项）
```

---

## 五、替换成自己的宠物形象

两种方式：

1. **用一张角色立绘自动生成**（推荐，当前使用的就是这种方式）：

   ```bash
   python tools/gen_assets_from_image.py 你的透明图.png
   ```

   - **输入已是透明背景 PNG**（推荐，如 `assets/source_character.png`）：脚本跳过去背，
     直接做边缘去白边 → 裁剪为 `assets/pet_base.png` → 生成 12 个状态 GIF 与托盘图标。
   - **输入为白底/带气泡的普通图片**：脚本自动去白底 → 连通域保留最大主体（去水印/杂块）→
     去除右上角对话气泡 → 裁剪并生成动画。
     注意：去气泡的边界坐标是按最初那张立绘调的，换图后如残留气泡，微调
     `remove_bubble()` 里的斜线参数，或先用抠图工具导出透明 PNG 再运行脚本。

   **姿势扩展**：在 `assets/poses/` 放透明 PNG，按文件名关键词自动接入：
   - `blink` → 待机眨眼帧；`wave` → 开心/说话挥手帧；`crawl*` → 爬行关键帧
   - `shy` / `warn` / `rest` → 对应状态的专用立绘（如 `pose_rest.png` 为躺下盖被子睡觉）
   - 横向躺姿会自动按 1.45 倍放大以匹配其他姿势的视觉体积

   GIF 采用独立透明索引 + 二值透明，不会出现黑框或品红/白边。当前立绘为 AI 生成图像的优化重绘与精细抠图版本。

   **双动画模式**：脚本会同时输出两套 GIF ——
   - 精致模式：`assets/animations/hd/<state>.gif`（统一 60 帧，由 16 帧关键动画循环按时间重采样展开 + 亚像素位移）
   - 性能模式：`assets/animations/<state>.gif`（统一 30 帧，省资源）；两套总周期完全一致，动作节奏不变

   在「⚙️ 设置 → 🎨 外观与行为 → 动画质量」切换，保存后立即重载当前状态动画，无需重启。

2. **手动放 GIF/APNG**：在 `assets/animations/` 下按状态名放同名文件
   （`idle.gif`、`thinking.gif`、`speaking.gif`、`happy.gif`、`remind.gif`、
   `working.gif`、`break.gif`、`sleep.gif`、`crawl.gif`、`shy.gif`、`warn.gif`、`rest.gif`），无需改代码；
   向右爬行会使用镜像素材 `crawl_r.gif`（生成脚本会自动产出，缺失时自动回退到 `crawl.gif`）。
   可选再放一份 60 帧版到 `assets/animations/hd/` 供精致模式使用；不放时精致模式自动回落到性能模式素材。
   窗口遮罩会按当前帧 alpha 自动重建，素材四周保留透明边距即可保证"空白区域可穿透"。

---

## 六、常见问题

- **启动后说"未配置 API Key"**：确认 `.env` 里 `DEEPSEEK_API_KEY=sk-...`，且文件在项目根目录；或右键宠物 →「⚙️ 设置」里填。
- **想换人格**：右键宠物 → 🎭 切换人格；或在设置里选，也可在 config.yaml 里新增预设。
- **想加提醒**：双击宠物 →「番茄钟/提醒」页 → 选「每日定时」或「N 分钟后」→ 填标题 → 添加。
- **想看聊过什么**：双击宠物 →「聊天记录」页，可按日期/角色/关键词筛选，导出 JSON 或 Markdown。
- **休息时不想被打扰**：右键 →「🌙 休息模式」，会躺下盖被子睡觉，并暂停爬行、主动关心和自律监督。
- **想让桌宠立刻爬一圈**：右键宠物或托盘 →「🐾 现在爬一会儿（一键爬行）」，也会自动往屏幕底边爬；数据面板的「🐾 爬一会儿」按钮同效。爬行期间不动键鼠没关系，到时自动停，想提前停就再点一次或左键戳它一下。
- **想改爬行/透明度/帧率**：右键 →「⚙️ 设置」→「🎨 外观与行为」，保存即生效。
- **想换动画质量**：同样在「🎨 外观与行为 → 动画质量」：精致模式（60 帧更顺滑）或性能模式（30 帧更省资源），选完保存立即生效。
- **帧率含义**：待机/互动帧率是播放上限，默认 60 表示按素材自身节奏全速播放（精致 60 帧 / 性能 30 帧总周期一致）；调低才会按比例放慢动画。
- **想导出数据**：双击宠物 →「导出」页，或「聊天记录」页单独导出对话。
- **内存/CPU**：可在设置里调低 `idle_fps` 让待机动画更省电，采集批量写库；可用 `python main.py --bench 40` 复测。
