# -*- coding: utf-8 -*-
"""主题 token：麦当劳品牌视觉体系（Golden Arches）。

设计来源
--------
麦当劳官方品牌规范，而不是任何插画/海报风格的模仿：

- **配色**：``#FFC72C`` 金黄拱门（主）+ ``#DA291C`` 麦当劳红（辅）
  + ``#27251F`` 暖黑。三色制，和麦当劳门店招牌一致。
- **形状**：来自**金拱门的曲线**——弧线与圆、大圆角、胶囊形。
  拒绝斜切、撕裂、拼贴歪斜（那些属于海报朋克，和「友好亲切」的品牌气质相反）。
- **排版**：字重要重、字号要大，但**不刻意错位**；数字用系统圆体（``ui-rounded``），
  让大数字有圆润厚重感。
- **气质**：友好、亲切、有食欲（I'm lovin' it），不是压迫感。

深色默认（暖焦糖黑 + 金黄），亮色为奶油白 + 红。
本项目落地为 CSS 变量 + 装饰层，不引入任何字体/图片外链。
"""
from ._tokens import DARK_MCD, LIGHT_MCD

#: 主题注册表。key 即 ``--theme`` 参数值与 ``data-theme`` 属性值。
THEMES = {
    "dark": DARK_MCD,
    "light": LIGHT_MCD,
}

DEFAULT_THEME = "dark"

#: 图表配色（麦当劳品牌色系：金黄 → 红 → 橙 → 暖棕 → 浅金 → 深红）
#: 全部为暖色调，保证与品牌一致；顺序即图例顺序。
CHART_PALETTE = [
    "#FFC72C",  # 金黄拱门
    "#DA291C",  # 麦当劳红
    "#FF9E1B",  # 薯条橙
    "#8B5A2B",  # 牛肉棕
    "#FFE0A3",  # 浅金（浅底上也有对比）
    "#A5140F",  # 深红
]


def css_vars(name="dark"):
    """产出 ``:root{--x:y;...}`` 片段（键名 ``_`` → ``-``）。"""
    theme = THEMES.get(name, DARK_MCD)
    return "".join("--%s:%s;" % (k.replace("_", "-"), v) for k, v in theme.items())


def theme_map_for_js():
    """产出可内联进 JS 的主题表（键名已转为 CSS 变量名）。"""
    return {tname: {k.replace("_", "-"): v for k, v in t.items()}
            for tname, t in THEMES.items()}
