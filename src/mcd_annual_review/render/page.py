# -*- coding: utf-8 -*-
"""组装层：把场景 + 动效资源拼成**单文件、零外链**的 HTML。

产物约束（项目硬规矩）：
- 所有 CSS / JS 内联，无 CDN、无外链字体、无远程图片
- 图表与插画全部内联 SVG
- 可离线打开与分享

导航说明
--------
**没有底部控制条**。导航靠：滚轮 / 键盘（↑↓ 空格 Home End）/ 触摸滑动 /
点击空白处 / 侧边导轨 / 封面按钮。点一下 = 加速显示本屏剩余内容，
内容显示完后再点 = 翻到下一屏。
"""
from .._schema import ENGINE, SCHEMA_VERSION
from .. import config as C
from . import motion
from .scenes import render_scenes
from .theme import DEFAULT_THEME

_TPL = """<!DOCTYPE html>
<html lang="zh-CN" data-theme="%(theme)s">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"/>
<meta name="color-scheme" content="dark light"/>
<meta name="description" content="%(app_name)s —— 基于麦当劳 MCP 历史订单的个人年度报告，单文件、零外链、可离线打开"/>
<meta name="generator" content="mcd-annual-review · %(engine)s v%(schema)s"/>
<title>%(app_title)s</title>
<style>%(css)s</style>
<script>document.documentElement.className+=" deck-ready";</script>
</head>
<body>
<div class="progress"><i id="progressBar"></i></div>

<div class="hud">
  <div class="hud-chapter" id="chapterLabel">封面</div>
  <div class="hud-right">
    <button class="icon-btn" id="btnSound" type="button"
            title="配乐与节拍音效（Web Audio 实时合成，无音频文件）"
            aria-label="开关配乐">♪</button>
    <button class="icon-btn" id="btnPoster" type="button"
            title="生成分享卡片（PNG）" aria-label="生成分享卡片">⬇</button>
    <button class="icon-btn" id="btnReplay" type="button"
            title="重播本屏（R）" aria-label="重播本屏">⟳</button>
    <button class="icon-btn" id="btnMotion" type="button"
            title="动效 / 省电模式" aria-label="切换动效">✧</button>
    <button class="icon-btn" id="btnThemeTop" type="button"
            title="明暗主题" aria-label="切换主题">◐</button>
  </div>
</div>

<div class="stage" id="stage">
  <div class="track" id="track">
%(scenes)s
  </div>
  <canvas id="fx" aria-hidden="true"></canvas>
</div>

<div class="rail" id="rail" role="tablist" aria-label="章节导航"></div>

<div class="hint" id="hint" aria-hidden="true">
  <span>向下滑动 / 点击继续</span>
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
       stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
    <path d="M12 5v14M19 12l-7 7-7-7"/>
  </svg>
</div>
<div class="advance-cue" id="advanceCue">点击加速 ▸▸</div>

<div class="badge%(badge_cls)s">数据来源：%(badge_txt)s</div>

<script type="application/json" id="mcwData">%(data)s</script>
<script>%(js)s</script>
</body>
</html>
"""


def poster_data(model):
    """导出分享卡片所需的最小数据集。

    内联成一个 JSON 脚本块（几百字节），不额外请求、不外链。
    只放「年度名片」上真的要印的那几项，不放整个 model。
    """
    if not model:
        return {}
    ov = model.get("overview") or {}
    per = model.get("period") or {}
    persona = model.get("persona") or {}
    top = (model.get("top_items") or [{}])[0]
    return {
        "year": per.get("year", ""),
        "span": "%s ~ %s" % (per.get("first_date", ""), per.get("last_date", "")),
        "orders": ov.get("total_orders", 0),
        "spend": round(ov.get("total_spend", 0), 2),
        "calories": ov.get("total_calories", 0),
        # 注意字段名：客单价是 avg_spend，主场门店在 overview.top_store
        # （不是 avg_order / peaks.store——peaks 里只有 busiest_day 等三项）
        "avg": round(ov.get("avg_spend", 0), 2),
        "days": ov.get("freq_days", 0),
        "persona": persona.get("main", ""),
        "item": top.get("name", ""),
        "itemCount": top.get("count", 0),
        "store": ov.get("top_store", ""),
        "demo": model.get("source") == "demo",
    }


def _json_for_script(obj):
    """安全内联 JSON：避免字面量里的 ``</script>`` 提前闭合脚本块。"""
    import json
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace(
        "</", "<\\/")


def build_html(model, theme=DEFAULT_THEME, enabled=None, engine=ENGINE):
    """model dict（或 None 表空态）→ 完整单文件 HTML 字符串。"""
    enabled = C.SCENES_ENABLED if enabled is None else enabled
    scenes = render_scenes(model, enabled)

    src = (model or {}).get("source", "demo")
    if src == "demo":
        badge_cls, badge_txt = " demo", "演示数据（非真实订单）"
    elif src == "real":
        badge_cls, badge_txt = "", "麦当劳 MCP 实时数据"
    else:
        badge_cls, badge_txt = "", str(src)

    return _TPL % {
        "app_name": C.APP_NAME,
        "app_title": C.APP_TITLE,
        "theme": theme,
        "css": motion.motion_css(theme),
        "js": motion.motion_js(),
        "scenes": "\n".join(scenes),
        "badge_cls": badge_cls,
        "badge_txt": badge_txt,
        "data": _json_for_script(poster_data(model)),
        "engine": engine,
        "schema": SCHEMA_VERSION,
    }
