# -*- coding: utf-8 -*-
"""主题 token 的具体数值（与 theme.py 分离，仅放数据）。

命名约定
--------
所有键会被转成 CSS 变量（``_`` → ``-``），例如 ``accent_2`` → ``--accent-2``。
键名保持稳定，避免 JS 侧引用失效。

视觉体系：麦当劳品牌（Golden Arches）
------------------------------------
取自麦当劳官方品牌色，而不是任何插画/海报风格的模仿：

- ``#FFC72C`` 金黄拱门（Golden Arches Yellow）——**主色**
- ``#DA291C`` 麦当劳红（McDonald's Red）——次强调 / 行动色
- ``#27251F`` 暖黑（官方黑不是纯黑，带一点暖调）

形状语言来自**金拱门的曲线**：弧线与圆，不用斜切与撕裂。
气质是「友好、亲切、有食欲」，与压迫感的海报风相反。
"""

#: 深色（默认）：暖焦糖黑 + 金黄拱门。沉浸感强，年度报告的默认观感。
DARK_MCD = {
    # 基底（暖调近黑，模拟夜间招牌下的暖光）
    "bg": "#17110C",
    "bg_2": "#221810",
    "panel": "#241A12",
    "panel_2": "#2F2116",

    # 文字层级
    "text": "#FFF6E5",       # 奶油白
    "muted": "#CBBBA4",
    "faint": "#8C7C66",

    # 强调：金黄为主，红为辅
    "accent": "#FFC72C",       # 金黄拱门
    "accent_2": "#DA291C",     # 麦当劳红
    "accent_ink": "#1A1206",   # 压在金黄底上的字色
    "brand": "#FFC72C",
    "gold": "#FFC72C",
    "red": "#DA291C",

    # 装饰
    "grid": "rgba(255,199,44,.09)",
    "border": "rgba(255,246,229,.15)",
    "arch": "#FFC72C",         # 拱门弧线
    "arch_2": "#DA291C",
    "tape": "rgba(255,199,44,.06)",
    "glow": "rgba(255,199,44,.26)",
    # 背景层用的暖光洗色。不能拿 bg-2 顶替——bg-2 和 bg 只差一点点，
    # 铺在深色底上等于看不见，12 套背景会糊成一片。
    "bd_wash": "rgba(255,199,44,.15)",
    # 拱形窗内的垫色：给文字垫对比，但刻意留半透明，不盖死窗外背景
    "win_fill": "rgba(23,17,12,.46)",
    "particle": "#FFC72C",
    "grain_op": ".04",

    # 兼容旧键名（形状语言已换，但键保留以免 JS/CSS 引用失效）
    "slash": "#FFC72C",
    "slash_2": "#DA291C",
}

#: 亮色：奶油白 + 麦当劳红。清爽，更接近官方平面物料。
LIGHT_MCD = {
    "bg": "#FFF8EC",
    "bg_2": "#F7EDDA",
    "panel": "#FFFFFF",
    "panel_2": "#FFF3E0",

    "text": "#241A12",
    "muted": "#6B5B45",
    "faint": "#9A8873",

    # 亮色下以红为主色（金黄在白底上对比不足），金黄作辅助
    "accent": "#DA291C",
    "accent_2": "#FFC72C",
    "accent_ink": "#FFFFFF",
    "brand": "#DA291C",
    "gold": "#F5A800",
    "red": "#DA291C",

    "grid": "rgba(36,26,18,.06)",
    "border": "rgba(36,26,18,.14)",
    "arch": "#FFC72C",
    "arch_2": "#DA291C",
    "tape": "rgba(36,26,18,.05)",
    "glow": "rgba(255,199,44,.38)",
    "bd_wash": "rgba(218,41,28,.10)",
    "win_fill": "rgba(255,255,255,.52)",
    "particle": "#FFC72C",
    "grain_op": ".05",

    "slash": "#FFC72C",
    "slash_2": "#DA291C",
}

#: 兼容旧名（旧代码/测试可能引用 P5R 常量名）
DARK_P5R = DARK_MCD
LIGHT_P5R = LIGHT_MCD
