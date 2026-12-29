"""从用户提供的角色立绘生成桌宠动画素材。

用法：python tools/gen_assets_from_image.py [图片路径]
默认使用 assets/source_character.png（首次会把剪贴板图复制过来）。

处理流程：
1. 洪水填充去除纯白背景（从四角出发）
2. 连通域分析只保留最大的角色主体（去掉气泡文字 / 水印等杂块）
3. 自动裁剪 -> assets/pet_base.png
4. 按状态机生成 12 个状态的 GIF（idle/thinking/speaking/happy/remind/working/break/sleep/crawl/shy/warn/rest）
   - 性能模式：assets/animations/<state>.gif（原帧数，省资源）
   - 精致模式：assets/animations/hd/<state>.gif（统一 16 帧，按半相位重采样插帧，总时长不变）
5. 用角色头像生成托盘图标
"""
from __future__ import annotations

import math
import shutil
import sys
from collections import deque
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parent.parent
ANIM_DIR = ROOT / "assets" / "animations"
HD_DIR = ANIM_DIR / "hd"          # 精致模式：16 帧插帧版
ICON_DIR = ROOT / "assets" / "icons"
POSES_DIR = ROOT / "assets" / "poses"
SRC_DEFAULT = ROOT / "assets" / "source_character.png"
ANIM_DIR.mkdir(parents=True, exist_ok=True)
HD_DIR.mkdir(parents=True, exist_ok=True)
ICON_DIR.mkdir(parents=True, exist_ok=True)
POSES_DIR.mkdir(parents=True, exist_ok=True)

W, H = 180, 200          # 与 config.yaml pet.width/height 一致
MAGIC = (255, 0, 255)    # 背景标记色

HD_FRAMES = 16           # 精致模式统一 16 帧（原 8 帧按半相位插帧）
BASE_SLOTS = 8           # 关键帧序列基准长度

# 状态 -> (帧数, 每帧ms, 动作)   幅度已调低：待机时安静浮动，不乱跳
# 帧数为性能模式（省资源）的帧数；精致模式固定 16 帧、总时长保持一致。
STATES = {
    "idle":     (12, 160, "bob"),
    "thinking": (8, 200, "tilt"),
    "speaking": (8, 130, "talk"),
    "happy":    (8, 110, "jump"),
    "remind":   (8, 180, "shake"),
    "working":  (8, 240, "bob"),
    "break":    (8, 300, "bob"),
    "sleep":    (6, 400, "sleep"),
    "crawl":    (8, 220, "crawl"),
    "shy":      (6, 220, "shy"),
    "warn":     (6, 260, "warn"),
    "rest":     (6, 500, "rest"),
}


# ---------------------------------------------------------------- 1. 去背景
def remove_background(img: Image.Image) -> Image.Image:
    img = img.convert("RGBA")
    rgb = img.convert("RGB")
    w, h = img.size

    # 从四个角 + 四条边中点洪水填充近似白色的背景
    seeds = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1),
             (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]
    for s in seeds:
        try:
            ImageDraw.floodfill(rgb, s, MAGIC, thresh=48)
        except Exception:
            pass

    px_rgb = rgb.load()
    px_a = img.load()
    for y in range(h):
        for x in range(w):
            if px_rgb[x, y] == MAGIC:
                r, g, b = px_rgb[x, y]
                px_a[x, y] = (r, g, b, 0)

    # 连通域：只保留最大主体，去掉气泡文字 / 水印等孤立小块
    keep = largest_component(img)
    for y in range(h):
        for x in range(w):
            if not keep[y * w + x]:
                r, g, b, _ = px_a[x, y]
                px_a[x, y] = (r, g, b, 0)
    return img


def largest_component(img: Image.Image) -> list[bool]:
    """返回 mask（行优先），只有最大连通域为 True。"""
    w, h = img.size
    alpha = img.getchannel("A")
    mask = [v > 8 for v in alpha.getdata()]
    seen = [False] * (w * h)
    best, best_size = None, 0

    for start in range(w * h):
        if not mask[start] or seen[start]:
            continue
        comp = []
        q = deque([start])
        seen[start] = True
        while q:
            i = q.popleft()
            comp.append(i)
            x, y = i % w, i // w
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < w and 0 <= ny < h:
                    j = ny * w + nx
                    if mask[j] and not seen[j]:
                        seen[j] = True
                        q.append(j)
        if len(comp) > best_size:
            best, best_size = comp, len(comp)

    out = [False] * (w * h)
    if best:
        for i in best:
            out[i] = True
    return out


def remove_bubble(img: Image.Image) -> Image.Image:
    """去除立绘右上角的对话气泡（斜线边界：上右为气泡，下左为角色）。"""
    img = img.crop(img.getchannel("A").getbbox())
    px = img.load()
    w, h = img.size
    X0 = min(232, w - 1)
    for y in range(0, min(165, h)):
        for x in range(X0, w):
            if y < 112 + (x - 232) * 0.55:
                r, g, b, a = px[x, y]
                px[x, y] = (r, g, b, 0)
    # 顶部残留的气泡边线
    for y in range(0, min(42, h)):
        for x in range(240, w):
            r, g, b, a = px[x, y]
            px[x, y] = (r, g, b, 0)
    img = img.crop(img.getchannel("A").getbbox())

    # 左侧残留的气泡弧线（白/灰/黑，保留蓝色头发）
    px = img.load()
    w, h = img.size
    for y in range(0, min(76, h)):
        for x in range(205, min(237, w)):
            r, g, b, a = px[x, y]
            if a != 0 and not (b - r > 25):
                px[x, y] = (r, g, b, 0)
    return img.crop(img.getchannel("A").getbbox())


# ---------------------------------------------------------------- 2. 生成动画
def fit_character(base: Image.Image) -> Image.Image:
    """缩放并贴到统一画布，脚底留边。"""
    max_w, max_h = W - 12, H - 12
    scale = min(max_w / base.width, max_h / base.height)
    im = base.resize((max(1, int(base.width * scale)),
                      max(1, int(base.height * scale))), Image.LANCZOS)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((W - im.width) // 2, H - im.height - 4))
    return canvas


def frame(base: Image.Image, dy: float, dx: float = 0.0,
          tilt: float = 0.0, squash: float = 1.0,
          brightness: float = 1.0, subpixel: bool = False) -> Image.Image:
    im = base
    if abs(tilt) > 0.05:
        im = im.rotate(tilt, resample=Image.BICUBIC, expand=False)
    if abs(squash - 1.0) > 0.005:
        nw, nh = im.width, max(1, int(im.height * squash))
        im = im.resize((nw, nh), Image.BICUBIC)
    if abs(brightness - 1.0) > 0.01:
        im = ImageEnhance.Brightness(im).enhance(brightness)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if subpixel and (abs(dx - round(dx)) > 1e-3 or abs(dy - round(dy)) > 1e-3):
        # 亚像素平移 + 双三次重采样：插帧后的半相位帧有真实位移，动作更顺滑
        shifted = im.transform((W, H), Image.AFFINE,
                               (1, 0, -dx, 0, 1, -dy),
                               resample=Image.BICUBIC)
        out.alpha_composite(shifted)
    else:
        out.alpha_composite(im, (int(dx), int(dy)))
    return out


KEY = (255, 0, 255)      # 透明区域填充色（角色中不存在品红，便于做透明索引）
ALPHA_CUT = 96           # GIF 只支持二值透明，低于此阈值的边缘像素判为透明


def _split_rgba(rgba: Image.Image):
    """返回 (仅含前景的RGB, 透明二值mask)。关键：绝不让品红与半透明边缘混合。"""
    a = rgba.getchannel("A")
    mask = a.point(lambda v: 255 if v >= ALPHA_CUT else 0)
    fg = rgba.convert("RGB")
    return fg, mask


def save_gif(frames, path: Path, durations):
    """共享调色板 + 独立透明索引：无黑框、无品红/白边残留。"""
    split = [_split_rgba(f) for f in frames]
    # 用首帧前景生成 254 色共享调色板，第 254 号槽位固定留给透明色
    fg0, mask0 = split[0]
    pal_img = fg0.quantize(colors=254, dither=Image.Dither.NONE)
    pal_list = list(pal_img.getpalette() or [])
    if len(pal_list) < 768:
        pal_list += [0] * (768 - len(pal_list))
    transparent_index = 254
    pal_list[transparent_index * 3: transparent_index * 3 + 3] = list(KEY)

    def _nearest_opaque(i):
        r, g, b = pal_list[i * 3], pal_list[i * 3 + 1], pal_list[i * 3 + 2]
        return min(range(transparent_index),
                   key=lambda j: (r - pal_list[j * 3]) ** 2
                   + (g - pal_list[j * 3 + 1]) ** 2
                   + (b - pal_list[j * 3 + 2]) ** 2)

    pframes = []
    for fg, mask in split:
        pf = fg.quantize(palette=pal_img, dither=Image.Dither.NONE)
        pf.putpalette(pal_list)
        data = pf.get_flattened_data() if hasattr(pf, "get_flattened_data") else pf.getdata()
        mdata = mask.get_flattened_data() if hasattr(mask, "get_flattened_data") else mask.getdata()
        # 前景像素不能落到透明槽位；透明像素强制落到透明槽位
        out = [transparent_index if m == 0 else (i if i < transparent_index else _nearest_opaque(i))
               for i, m in zip(data, mdata)]
        pf.putdata(out)
        pframes.append(pf)

    pframes[0].save(path, save_all=True, append_images=pframes[1:], loop=0,
                    duration=durations, disposal=2, transparency=transparent_index,
                    optimize=False)


def discover_poses(ref: Image.Image) -> dict:
    """读取 assets/poses/*.png 透明立绘，按统一尺度对齐，避免帧间角色大小跳变。

    命名约定：含 blink = 眨眼帧，含 wave = 挥手帧，其余作为备用姿势；
    所有图片均为透明背景 PNG（可用 AI 抠图工具生成）。
    """
    scale = min((W - 12) / ref.width, (H - 12) / ref.height)

    def _place(im: Image.Image, boost: float = 1.0) -> Image.Image:
        s = scale * boost
        im = im.resize((max(1, int(im.width * s)),
                        max(1, int(im.height * s))), Image.LANCZOS)
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        canvas.alpha_composite(im, ((W - im.width) // 2, H - im.height - 4))
        return canvas

    poses = {"base": _place(ref)}
    for p in sorted(POSES_DIR.glob("*.png")):
        try:
            opened = Image.open(p)
            if not is_pre_cutout(opened):
                continue
            cut = defringe_white(opened.convert("RGBA"))
            bbox = cut.getchannel("A").getbbox()
            if bbox:
                # 躺姿为横向构图，按统一比例会偏小，单独放大以匹配其他姿势的视觉体积
                boost = 1.45 if "rest" in p.stem.lower() else 1.0
                poses[p.stem.lower()] = _place(cut.crop(bbox), boost)
        except Exception:
            continue
    return poses


def _base_seq8(state: str, poses: dict) -> list:
    """8 槽关键帧基准序列：精致模式 16 帧按时间重采样，等于在原 8 帧之间补半相位帧。"""
    base = poses["base"]
    named = {k: v for k, v in poses.items() if k != "base"}
    blink = next((v for k, v in named.items() if "blink" in k), None)
    wave = next((v for k, v in named.items() if "wave" in k), None)
    crawl = [v for k, v in named.items() if "crawl" in k]
    other = [v for k, v in named.items()
             if not any(t in k for t in ("blink", "wave", "crawl",
                                        "shy", "warn", "rest"))]

    def _pick(tag: str):
        return next((v for k, v in named.items() if tag in k), None)

    if state == "crawl" and crawl:
        # 不再逐帧 a/b 快速切换（会像抖动），改为前探 3 帧 -> 收拢 3 帧 -> 缓冲 2 帧
        if len(crawl) >= 2:
            return [crawl[0], crawl[0], crawl[0], crawl[1],
                    crawl[1], crawl[1], crawl[0], crawl[0]]
        return [crawl[0]] * BASE_SLOTS
    if state in ("shy", "warn", "rest"):
        special = _pick(state)
        if special:
            return [special] * BASE_SLOTS
        if state == "rest" and blink:
            return [blink, blink, base, blink, blink, blink, base, blink]
        return [base] * BASE_SLOTS
    if state == "idle" and blink:
        seq = [base] * BASE_SLOTS
        seq[4] = blink
        seq[5] = blink
        return seq
    if state == "happy" and wave:
        return [base, wave, wave, wave, wave, base, wave, wave]
    if state == "speaking" and wave:
        return [base, wave, base, blink or base,
                base, wave, base, blink or base]
    if state == "sleep" and blink:
        return [blink, blink, base, blink, blink, blink, base, blink]
    if state == "remind" and wave:
        return [wave, base] * 4
    if state in ("working", "break") and blink:
        return [base, base, base, blink, base, base, base, base]
    if other:
        return [base, other[0], base, base, base, other[0], base, base]
    return [base] * BASE_SLOTS


def _pose_sequence(state: str, poses: dict, n: int) -> list:
    """按状态挑选关键帧序列，形成真正的表情/动作变化（而不只是整体位移）。

    - 性能模式：完全沿用原帧数与原关键帧分布，观感与旧版一致；
    - 精致模式（16 帧）：以 8 槽基准序列按时间重采样，每帧时长减半、总周期不变。
    """
    base = poses["base"]
    named = {k: v for k, v in poses.items() if k != "base"}
    blink = next((v for k, v in named.items() if "blink" in k), None)
    wave = next((v for k, v in named.items() if "wave" in k), None)
    crawl = [v for k, v in named.items() if "crawl" in k]
    other = [v for k, v in named.items()
             if not any(t in k for t in ("blink", "wave", "crawl",
                                        "shy", "warn", "rest"))]

    def _pick(tag: str):
        return next((v for k, v in named.items() if tag in k), None)

    if n == HD_FRAMES:
        seq8 = _base_seq8(state, poses)
        return [seq8[i * len(seq8) // n] for i in range(n)]

    if state == "crawl":
        if not crawl:
            return [base] * n
        if len(crawl) >= 2 and n >= 8:
            pat = [crawl[0], crawl[0], crawl[0], crawl[1],
                   crawl[1], crawl[1], crawl[0], crawl[0]]
            return [pat[int(i * len(pat) / n)] if n != len(pat)
                    else pat[i] for i in range(n)]
        return [crawl[0]] * n
    if state in ("shy", "warn", "rest"):
        special = _pick(state)
        if special:
            return [special] * n
        if state == "rest" and blink:
            return [blink, blink, base, blink, blink, blink]
        return [base] * n
    if state == "idle":
        # 约 1.9s 周期中自然眨眼 2 帧（~0.32s），其余时间安静浮动
        seq = [base] * n
        if blink and n >= 8:
            seq[n // 2] = blink
            seq[n // 2 + 1] = blink
        return seq
    if state == "happy":
        if wave:
            return [base, wave, wave, wave, wave, base, wave, wave]
        return [base] * n
    if state == "speaking":
        if wave:
            return [base, wave, base, blink or base,
                    base, wave, base, blink or base]
        return [base] * n
    if state == "sleep":
        if blink:
            return [blink, blink, base, blink, blink, blink]
        return [base] * n
    if state == "remind" and wave:
        return [wave, base, wave, base, wave, base, wave, base]
    if state in ("working", "break") and blink:
        return [base, base, base, blink, base, base, base, base]
    if other:
        return [base, other[0], base, base, base, other[0], base, base]
    return [base] * n


def build_state(base: Image.Image, state: str, n: int, dur: int, motion: str,
                poses: dict | None = None, out_dir: Path | None = None,
                durations: list | None = None, name: str | None = None,
                flip: bool = False):
    hd_mode = n == HD_FRAMES
    seq = _pose_sequence(state, poses or {"base": base}, n)
    frames = []
    for i in range(n):
        # 精致模式错开相位，避免对称运动在 16 采样点里出现完全重复帧
        t = (i + (0.04 if hd_mode else 0.0)) / n
        cur = seq[i % len(seq)]

        def _f(dy=0.0, dx=0.0, tilt=0.0, squash=1.0, brightness=1.0):
            if hd_mode:
                # 亚像素微摆（<0.5px 肉眼不可见），保证 16 帧都是独立有效帧
                dx += 0.45 * math.sin(2 * math.pi * t + 0.8)
            return frame(cur, dy=dy, dx=dx, tilt=tilt, squash=squash,
                         brightness=brightness, subpixel=hd_mode)

        if motion == "bob":
            f = _f(dy=math.sin(t * 2 * math.pi) * 2)
        elif motion == "tilt":
            f = _f(dy=math.sin(t * 2 * math.pi) * 1.2,
                   tilt=math.sin(t * 2 * math.pi) * 1.2)
        elif motion == "talk":
            f = _f(dy=math.sin(t * 4 * math.pi) * 1.2,
                   squash=1 + 0.015 * math.sin(t * 4 * math.pi))
        elif motion == "jump":
            f = _f(dy=-abs(math.sin(t * 2 * math.pi)) * 12)
        elif motion == "shake":
            f = _f(dy=0, dx=math.sin(t * 4 * math.pi) * 6)
        elif motion == "sleep":
            f = _f(dy=math.sin(t * 2 * math.pi) * 1.5, tilt=2.0,
                   brightness=0.75)
        elif motion == "crawl":
            # 爬行节奏：身体略前倾，重心左右摇摆 + 一拱一拱的起伏/前探，
            # 配合前探/收拢两套手部关键帧，避免整张图生硬平移的"滑行感"
            w = 2 * math.pi * t
            f = _f(dx=-1.8 * math.sin(w),
                   dy=2.4 - abs(math.sin(w)) * 2.4,
                   tilt=2.4 + 2.4 * math.sin(w),
                   squash=1.0 + 0.012 * math.sin(2 * w),
                   brightness=0.99 + 0.02 * math.cos(w))
        elif motion == "shy":
            f = _f(dy=math.sin(t * 2 * math.pi) * 1.2,
                   dx=math.sin(t * 4 * math.pi) * 1.5,
                   tilt=math.sin(t * 4 * math.pi) * 1.0)
        elif motion == "warn":
            f = _f(dy=-abs(math.sin(t * 2 * math.pi)) * 1.5,
                   tilt=math.sin(t * 2 * math.pi) * 0.6)
        elif motion == "rest":
            # 躺下盖被子：极缓慢的呼吸起伏，营造安稳睡眠感
            breath = math.sin(t * 2 * math.pi)
            f = _f(dy=breath * 1.2,
                   squash=1 + 0.012 * breath,
                   brightness=0.92)
        else:
            f = _f(dy=0)
        if flip:
            f = ImageOps.mirror(f)
        frames.append(f)

    out = (out_dir or ANIM_DIR) / f"{name or state}.gif"
    save_gif(frames, out, durations or [dur] * n)
    return out


def hd_durations(n: int, dur: int) -> list[int]:
    """精致模式每帧时长表：16 帧总周期与性能模式完全一致（GIF 以 10ms 为粒度）。"""
    total = n * dur
    base = (total // 10 // HD_FRAMES) * 10
    base = max(10, base)
    durs = [base] * HD_FRAMES
    rem = total - base * HD_FRAMES
    idx = 0
    while rem >= 10 and idx < HD_FRAMES:
        durs[idx] += 10
        rem -= 10
        idx += 1
    return durs


def build_tray_icon(base: Image.Image):
    im = base.copy()
    im.thumbnail((120, 120), Image.LANCZOS)
    canvas = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((128 - im.width) // 2, (128 - im.height) // 2))
    out = ICON_DIR / "tray.png"
    canvas.save(out)
    return out


def defringe_white(rgba: Image.Image) -> Image.Image:
    """去除 AI 抠图在白底上留下的半透明白色描边（仅处理半透明边缘像素）。"""
    im = rgba.convert("RGBA")
    px = im.load()
    w, h = im.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if 0 < a < 250:
                af = a / 255.0
                r = min(255, max(0, int((r - (1 - af) * 255) / af)))
                g = min(255, max(0, int((g - (1 - af) * 255) / af)))
                b = min(255, max(0, int((b - (1 - af) * 255) / af)))
                px[x, y] = (r, g, b, a)
    return im


def is_pre_cutout(img: Image.Image) -> bool:
    """判断输入是否已经是带透明背景的抠图结果。"""
    if img.mode not in ("RGBA", "LA") or "A" not in img.getbands():
        return False
    hist = img.getchannel("A").histogram()
    transparent = hist[0]
    return transparent / (img.width * img.height) > 0.10


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else SRC_DEFAULT
    if not src.exists():
        print(f"找不到图片：{src}")
        return 1
    if src.resolve() != SRC_DEFAULT.resolve():
        shutil.copy(src, SRC_DEFAULT)

    opened = Image.open(src)
    if is_pre_cutout(opened):
        print("1) 输入已带透明通道，直接使用 AI 抠图结果 + 边缘去白边 …")
        cut = defringe_white(opened.convert("RGBA"))
        bbox = cut.getchannel("A").getbbox()
        if not bbox:
            print("   失败：没有识别到主体")
            return 1
        cut = cut.crop(bbox)
    else:
        print("1) 去背景 + 去气泡 + 保留最大主体 …")
        cut = remove_background(opened)
        bbox = cut.getchannel("A").getbbox()
        if not bbox:
            print("   失败：没有识别到主体")
            return 1
        cut = remove_bubble(cut)
    cut.save(ROOT / "assets" / "pet_base.png")
    print(f"   主体尺寸 {cut.width}x{cut.height} -> assets/pet_base.png")

    print("2) 生成各状态 GIF …")
    poses = discover_poses(cut)
    print(f"   可用姿势：{', '.join(poses.keys())}")
    base = poses["base"]
    for state, (n, dur, motion) in STATES.items():
        p = build_state(base, state, n, dur, motion, poses)
        hd_durs = hd_durations(n, dur)
        hp = build_state(base, state, HD_FRAMES, hd_durs[-1], motion, poses,
                         HD_DIR, durations=hd_durs)
        print(f"   {state}.gif  性能 {n}帧/{p.stat().st_size/1024:.0f} KB"
              f"  |  hd/{state}.gif  精致 {HD_FRAMES}帧/{sum(hd_durs)}ms/"
              f"{hp.stat().st_size/1024:.0f} KB")
        if state == "crawl":
            # 向右行进的镜像版（朝向跟随移动方向）
            pr = build_state(base, state, n, dur, motion, poses,
                             name="crawl_r", flip=True)
            hr = build_state(base, state, HD_FRAMES, hd_durs[-1], motion, poses,
                             HD_DIR, durations=hd_durs, name="crawl_r", flip=True)
            print(f"   crawl_r.gif  镜像 {n}帧 | hd/crawl_r.gif {HD_FRAMES}帧"
                  f"  ({pr.stat().st_size//1024}KB / {hr.stat().st_size//1024}KB)")

    print("3) 托盘图标 …")
    print("  ", build_tray_icon(cut))
    print("完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
