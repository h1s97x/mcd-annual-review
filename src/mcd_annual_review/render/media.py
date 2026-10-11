# -*- coding: utf-8 -*-
"""插画素材层：把 ``assets/img/*.webp`` 以 base64 data URI 内联进报告。

设计取舍
--------
* **素材预先压好再入库**：``scripts/prepare_assets.py`` 负责抠图 / 去水印 / 缩图 /
  转 WebP（每张 10~25 KB）。所以运行时不依赖 Pillow，只做 base64 编码。
* **缺图不影响生成**：找不到素材就返回空串，那一屏照常渲染（只是没有插画）。
  这样素材可以渐进补齐，CI 与别人 clone 后也不会因为少图而构建失败。
* **内联而不是外链**：项目的硬规矩是单文件、零外链、可离线打开。
  data URI 属于内联，不算外链。
"""
import base64
import os

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "img")

#: 场景 → 插画名。对齐参考案例的做法：**每屏一张呼应本屏主题的道具/角色**。
#: （掘金用海底世界角色串场，酷狗用封面图；我们简化成一个吉祥物 + 对应道具。）
SCENE_ART = {
    "cover": "cover",        # 吉祥物 + 全套食物（主视觉）
    "overview": "hero",      # 端着餐盘（已具备）
    "spend": "wallet",       # 抱钱袋
    "calories": "burn",      # 举哑铃
    "category": "menu",      # 食物分类摆放
    "top_items": "burger",   # 汉堡特写
    "time_of_day": "clock",  # 时钟
    "weekday": "calendar",   # 日历
    "story": "night",        # 打盹（深夜钩子）
    "highlights": "trophy",  # 奖杯
    "persona": "mirror",     # 照镜子 / 徽章
    "outro": "wave",         # 挥手告别
    "empty": "empty",        # 空账本 + 笔（空态屏：故事还没开始写）
}

#: 整屏宣言类的屏用大号居中插画；其余屏让插画骑在拱窗侧边。
HERO_SLOTS = {"cover", "outro", "empty"}

#: 数据屏的插画站位，左右交替——避免每屏构图一个样。
#: **写死而不是用 hash()**：Python 的字符串 hash 每次进程都不同，
#: 那样生成出来的 HTML 会不稳定，测试也会飘。
SLOT_OVERRIDE = {
    "overview": "art-right",
    "spend": "art-left",
    "calories": "art-right",
    "category": "art-left",
    "top_items": "art-right",
    "time_of_day": "art-left",
    "weekday": "art-right",
    "story": "art-left",
    "highlights": "art-right",
    "persona": "art-left",
}

_cache = {}


def art_uri(name):
    """返回 ``data:image/webp;base64,...``；素材不存在时返回 None。"""
    if not name:
        return None
    if name in _cache:
        return _cache[name]
    path = os.path.join(_DIR, name + ".webp")
    uri = None
    if os.path.isfile(path):
        try:
            with open(path, "rb") as f:
                uri = ("data:image/webp;base64,"
                       + base64.b64encode(f.read()).decode("ascii"))
        except OSError:
            uri = None
    _cache[name] = uri
    return uri


def slot_for(key):
    """插画位置：整屏宣言用居中，数据屏左右交替（避免每屏构图一样）。"""
    if key in HERO_SLOTS:
        return "art-hero"
    return SLOT_OVERRIDE.get(key, "art-right")


def art_html(key):
    """某一屏的插画 DOM。没有素材就返回空串（优雅降级）。"""
    name = SCENE_ART.get(key)
    uri = art_uri(name)
    if not uri:
        return ""
    return ('<div class="art %s" data-art="%s" aria-hidden="true" '
            'style="background-image:url(%s)"></div>' % (slot_for(key), name, uri))


def available():
    """当前已入库的插画名列表（用于自检 / 文档）。"""
    if not os.path.isdir(_DIR):
        return []
    return sorted(os.path.splitext(f)[0] for f in os.listdir(_DIR)
                  if f.endswith(".webp"))


def missing():
    """还没有素材的场景 key（缺图不报错，只是那屏没有插画）。"""
    return sorted(k for k, v in SCENE_ART.items() if art_uri(v) is None)
