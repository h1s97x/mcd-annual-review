# -*- coding: utf-8 -*-
"""场景层：把 model 渲染成「一屏一主题」的章节 DOM。

设计原则（麦当劳品牌版 · Golden Arches）
------------------------------------
形状语言只有两种：**弧线**（金拱门的 ∩）和**圆**（大圆角、胶囊、波点）。
气质是友好亲切，不是压迫感——所以不倾斜、不撕裂、不错位排版。

1. **每屏结构不套模板**：按内容选用不同的信息层级组合——
   有的主打「大字金句 + 数据」，有的主打「图表 + 小字注解」，
   有的主打「超大字 + 一行总结」。拒绝平铺直叙。
2. **信息必须分级**：每屏至少包含
   大字（.hero-num / .rant）· 中字（.title-slab / .tile-v）· 小字（.line / .footnote）
   三类中的两类以上，形成视觉层级。
3. **逐步演出**：元素按 ``data-beat`` 分拍，引擎一拍一拍放出来；
   点一下可加速。同一拍的多个元素同时入场。
4. **动效只挂 data 属性**：场景层不写 CSS 动画、不写 JS。
5. **不溢出**：每屏内容量受控，字号用 clamp/vh 双约束，避免超出视口。

返回 ``<section class="scene">`` 片段列表，由 ``page.py`` 组装。
"""
from .. import config as C
from . import charts, media
import re as _re

# ---------------------------------------------------------------- 小工具


def _tile(k, v, d="", accent=False, beat=0, anim="fade"):
    """一张数据卡。v 若为纯数字/金额则自动放大（.num）。"""
    raw = _re.sub(r"<[^>]+>", "", str(v))          # 去掉可能的标签再判断
    is_num = bool(_re.fullmatch(
        r"[¥$]?[\d,]+(\.\d+)?\s*[%单份个天次元]?", raw.strip()))
    cls = "num" if is_num else ""
    if accent:
        cls += " acc"
    return ('<div class="tile" data-anim="%s" data-beat="%d">'
            '<div class="tile-k">%s</div>'
            '<div class="tile-v%s">%s</div>'
            '%s</div>') % (anim, beat, k, (" " + cls) if cls else "", v,
                           ('<div class="tile-d">%s</div>' % d) if d else "")


def _tiles(tiles, cls=""):
    return '<div class="tiles %s">%s</div>' % (cls, "".join(tiles))


def _grid_cls(n):
    """按卡数挑列数，**保证不留死格子**。

    ``.tiles`` 的列数是写死的（默认两列、``three`` 三列、``one`` 一列），
    卡数除不尽列数就会空出一块 —— 这是肉眼最容易看出"没做完"的破绽
    （第二章右栏两张卡套三列、第九章三张卡套两列，都踩过）。
    能整除就用固定列，除不尽（5、7…）才交给 ``dense`` 的 auto-fit 自己分。
    """
    if n <= 1:
        return "one"
    if n % 2 == 0:
        return ""
    if n % 3 == 0:
        return "three"
    return "dense"


def _count(value, prefix="", suffix="", decimals=0, cls="", dur=1250,
           beat=0, anim="fade"):
    """滚动计数的大数字。

    HTML 里写**真实值**（而不是 0），这样：
    - 禁用 JS / 动画被节流时，用户看到的仍是正确数字；
    - 屏幕阅读器与 PDF 导出拿到的是真值。
    JS 启用动效时会从这个真值"从 0 滚上来"，属渐进增强。
    """
    shown = ("{:,}".format(round(value)) if decimals == 0
             else "{:,.{d}f}".format(value, d=decimals))
    return ('<span class="hero-num %s" data-count="%s" data-prefix="%s" '
            'data-suffix="%s" data-decimals="%d" data-count-dur="%d" '
            'data-anim="%s" data-beat="%d">%s%s%s</span>'
            % (cls, value, prefix, suffix, decimals, dur, anim, beat,
               prefix, shown, suffix))


def _hero(inner, beat=0, anim="rise", unit=""):
    u = ('<span class="hero-unit">%s</span>' % unit) if unit else ""
    return ('<div class="hero" data-anim="%s" data-beat="%d">%s%s</div>'
            % (anim, beat, inner, u))


def _kicker(text, beat=0):
    return ('<div class="kicker" data-anim="pop" data-beat="%d">%s</div>'
            % (beat, text))


def _rant(html, beat=1, anim="fade", cls=""):
    return '<p class="rant %s" data-anim="%s" data-beat="%d">%s</p>' % (
        cls, anim, beat, html)


def _line(html, beat=0, anim="fade", cls=""):
    return '<div class="line %s" data-anim="%s" data-beat="%d">%s</div>' % (
        cls, anim, beat, html)


def _sub(html, beat=0, anim="fade"):
    """副标题 / 数据句：紧跟主数字的一句语境说明。

    和大字金句（``.rant``）分工不同——``rant`` 负责「喊」，``sub`` 负责
    「交代」：这个数字覆盖了多久、平均下来是多少、从哪儿算出来的。
    它贴在 hero 正下方当注释读，字号介于 ``.line`` 与 ``.footnote`` 之间，
    于是每屏的层级变成：**章 → 数 → 释 → 句 → 图/卡 → 注**，
    信息有了呼吸的台阶，而不是数字和结论挤在一起。
    """
    return '<div class="sub" data-anim="%s" data-beat="%d">%s</div>' % (
        anim, beat, html)


def _foot(html, beat=0, cls=""):
    return ('<div class="footnote %s" data-anim="fade" data-beat="%d">%s</div>'
            % (cls, beat, html))


def _box(html, beat=0):
    return '<div class="chart-box" data-anim="scale" data-beat="%d">%s</div>' % (
        beat, html)


#: 桌面双栏的分栏点。放在「话说完了」与「数据上场」之间。
#:
#: 为什么用标记而不是两套模板：窄屏下 `.col {display:contents}` 让这两个包裹层
#: "透明"，子元素仍是 `.scene-inner` 的直接 flex 子项——**DOM 与单栏版完全一致**，
#: 不会多出一层盒模型，也不需要为它写任何间距规则。桌面才真正变成两栏。
SPLIT = "<!--col-->"


def _backdrop(key):
    """**每屏一套背景构图**，但共用同一套母题。

    年度报告不该每屏都一样——翻页要有新鲜感，可主题又必须是一套的。
    所以这里的规则是：**母题恒定，构图每屏不同**。

    母题（全部来自麦当劳品牌）：
      - 拱形 ∩（金拱门的曲线）
      - 同心圆环 / 放射光束 / 斜向条纹 / 圆点长廊 / 水平光带
      - 品牌色只在「金」与「红」之间交替，不出第四种颜色

    每屏挑其中一到两种重新编排（位置、朝向、尺度、疏密），
    于是 12 屏各有各的样子，但一眼仍是同一份报告。

    只取「拱形」这一形状语言，**不复制 M 商标图形**（那是注册商标，
    而赛事声明里也明确本仓库不构成商标授权）。
    """
    return '<div class="backdrop bd-%s" aria-hidden="true"></div>' % key


def _num(v, dec=0):
    """千分位数字。``dec=0`` 时先取整再去格式化——``round`` 返回的是 float，
    直接扔给 ``"{:,}".format`` 会得到 ``"168.0"``，金额上很出戏。"""
    return ("{:,}".format(int(round(v))) if dec == 0
            else "{:,.1f}".format(v))


# ---------------------------------------------------------------- 场景


def scene_cover(m):
    """封面 / 授权屏：**一个个人数字都不出现**，只提问、等用户翻开。

    封面是整份报告里最可能被截图、被转发、被投到大屏的一屏——
    它必须是「给谁看都安全」的那一屏。所以这里不写下单次数、金额、热量：
    用户点下「翻开账本」之后，数据才从第一章开始逐屏出现。
    （这条规则和 demo / real 无关：真实的报告会转发，演示的报告会当样例发，
    两类封面都不该替用户先开口。）

    为什么这一屏只做声明、不做真正的授权动作
    ------------------------------------------
    授权发生在**终端**，不在这里：Token 交给 ``scripts/fetch_orders.py``
    （读 ``MCD_MCP_TOKEN``），本机拉数、本机算、本机产出这份 HTML。
    这个文件是静态单文件，没有后端可以承接凭据——如果让用户往网页里填
    Token，它只能落在浏览器里，还要对方域名放开 CORS，并且直接违背
    ``MCP_INTEGRATION.md`` §5 的红线（Token 不进生成的 HTML）。
    所以封面只说事实：数据在本机生成、未上传；真实数据的报告再补一句
    转发提醒。真正的操作步骤写在空态屏（``scene_empty``）。
    """
    per = m["period"]
    is_demo = m["source"] == "demo"
    if is_demo:
        provenance = "数据来源：演示数据（非真实订单）"
        notice = ('<span class="check">✓</span> 全在本机生成、未上传；'
                  '不含真实账号信息，可放心转发')
        notice_cls = ""
    else:
        provenance = "数据来源：本机从麦当劳 MCP 拉取"
        notice = ('⚠ 全在本机生成、未上传，但含你的真实消费统计：'
                  '转发前请先删除或自行脱敏')
        notice_cls = " warn"
    inner = (
        _kicker(C.APP_NAME, 0)
        + '<div class="cover-year" aria-hidden="true" data-anim="fade" data-beat="0">%s</div>'
        % per["year"]
        + _rant('这一年，<br/>你在麦门<br/>留下了多少瞬间？', 1, "slide",
                "rant-cover")
        + '<div class="btn-row" data-anim="scale" data-beat="2">'
          '<button class="btn" id="startBtn" type="button">翻开账本 ✦</button>'
          '<button class="btn ghost" id="btnMusicCover" type="button" '
          'aria-pressed="false">♪ 开启配乐</button>'
          '</div>'
        + _foot(C.APP_SUBTITLE, 3, "title")
        + _foot(provenance, 3)
        + _foot(notice, 3, notice_cls)
    )
    return _scene("cover", 0, "封面", inner, extra_class="scene-cover",
                  particles=26)


def scene_overview(m):
    """年度总览：主数字（下单次数）+ 数据句 + 金句 + 数据卡。"""
    ov, per = m["overview"], m["period"]
    per_week = ov["total_orders"] / max(1.0, per["span_days"] / 7.0)
    inner = (
        _kicker("第一章 · 年度总览", 0)
        + _hero(_count(ov["total_orders"], dur=1300, beat=1), 1, "rise", "次下单")
        + _sub('%s 到 %s &nbsp;·&nbsp; 平均每周 <em>%.1f</em> 单'
               % (per["first_date"], per["last_date"], per_week), 2)
        + _rant('平均每 <b>%s</b> 天，<br/>你就想再来一次' % ov["freq_days"], 3)
        + SPLIT
        + _tiles([
            _tile("主战场", ov["top_store"],
                  "在此下了 %d 单" % ov["top_store_orders"], True, 4),
            _tile("最常光顾", "%s" % m["peaks"]["weekday"]["label"],
                  "%d 单落在这天" % m["peaks"]["weekday"]["count"], False, 4),
            _tile("到店 / 外送",
                  "%d / %d" % (ov["total_orders"] - ov["takeout_orders"],
                               ov["takeout_orders"]),
                  "堂食与外送之比", False, 5),
            _tile("跨域时间", "%d 天" % per["span_days"],
                  "%s 起" % per["first_date"], False, 5),
        ])
    )
    return _scene("overview", 1, "年度总览", inner, particles=16)


def scene_spend(m):
    """真金白银：超大字金额（主角）+ 数据句 + 换算金句 + 两张卡 + 花费排行。

    右栏刻意铺满：早先只有两张卡、还套了三列网格，半栏里 1/3 是空的，
    看上去像没做完。现在卡片走默认两列（各占半栏）填满宽度，
    下面再挂一张**按花费而不是按份数**排的榜单——第五章的榜单按份数排，
    这里换个视角回答"钱到底花在了哪儿"。
    """
    ov, fu, per = m["overview"], m["fun"], m["period"]
    weekly_points = m["weekly"]["points"]
    peak_week = (max(weekly_points, key=lambda w: w["spend"])
                 if weekly_points else None)

    by_spend = sorted(m["top_items"], key=lambda it: -it["spend"])
    chart = _box(charts.hbar_chart(
        [{"name": it["name"], "value": it["spend"]} for it in by_spend[:4]],
        formatter=lambda v: "¥%s" % _num(v)), 5) if by_spend else ""

    inner = (
        _kicker("第二章 · 真金白银", 0)
        + _hero(_count(int(round(ov["total_spend"])), prefix="¥", dur=1500,
                       beat=1, cls="acc"), 1, "rise")
        + _sub('%d 天里，平均每天为快乐买单 <em>¥%.1f</em>'
               % (per["span_days"],
                  ov["total_spend"] / max(1, per["span_days"])), 2)
        + _rant('折合 <span class="big">%d</span> 个巨无霸'
                % fu["big_mac_count"], 3)
        + SPLIT
        + _tiles([
            _tile("客单价", "¥%.1f" % ov["avg_spend"], "每单出手", True, 4),
            _tile("最贵一单", "¥%.0f" % ov["max_order_spend"],
                  ov["max_order_name"], False, 4),
        ])
        + chart
        + (_foot('花得最狠的一周是 <b>%s</b> 那周 · ¥%s'
                 % (peak_week["label"], _num(peak_week["spend"])), 6)
           if peak_week else "")
    )
    return _scene("spend", 2, "真金白银", inner,
                  extra_class="wide-data", particles=18)


def scene_calories(m):
    """热量账本：折线图为主角（生长入场）+ 一行总结 + 两张卡。"""
    ov, wk, fu = m["overview"], m["weekly"], m["fun"]
    series, budget = wk["calories_series"], wk["budget"]
    chart = charts.line_chart(series, wk["labels"], baseline=budget, unit="kcal")
    # 预算线没画出来（预算离实际太远）时，脚注不能再说「虚线为……」，
    # 否则又变成「指着一处不存在的东西解释」（第五章踩过同样的坑）。
    if charts.shows_baseline(series, budget):
        budget_note = ('虚线为建议周预算 %s kcal · 有 <b>%d</b> 周超标'
                       % ("{:,}".format(budget), wk["over_budget_weeks"]))
    else:
        budget_note = ('你最高的一周是 <b>%s</b> kcal，还没碰到建议周预算 %s kcal'
                       % ("{:,}".format(wk["max_calories"]),
                          "{:,}".format(budget)))
    inner = (
        _kicker("第三章 · 热量账本", 0)
        + _hero(_count(ov["total_calories"], cls="acc wide", dur=1600,
                       beat=1), 1, "rise", "kcal")
        + _sub('平均每单 <em>%s</em> kcal，一天最多烧掉 <em>%s</em> kcal'
               % ("{:,}".format(ov["avg_calories"]),
                  "{:,}".format(ov["max_order_calories"])), 2)
        + _rant('大约要跑 <span class="big">%d</span> 小时<br/>'
                '<span class="sm">才能消耗掉这一年的快乐</span>'
                % fu["run_hours"], 3)
        + SPLIT
        + _box(chart, 4)
        + _foot(budget_note, 5)
    )
    return _scene("calories", 3, "热量账本", inner,
                  extra_class="wide-data", particles=14)


def scene_category(m):
    """品类偏好：环形图 + 金句点题（主角是图）。"""
    cats = m["categories"] or [{"name": "暂无数据", "spend": 1,
                                "calories": 0, "count": 0}]
    donut = charts.donut_chart(cats, "spend", center_label="总花费", unit="¥")
    top = cats[0]
    total_spend = sum(c["spend"] for c in cats) or 1
    share = top["spend"] / total_spend * 100
    rest = cats[1:4]
    legend = " · ".join("%s %d%%" % (c["name"], round(c["spend"] / total_spend * 100))
                        for c in rest)
    inner = (
        _kicker("第四章 · 品类偏好", 0)
        + _hero(_count(int(round(top["spend"])), prefix="¥", dur=1400,
                       beat=1, cls="sm acc"), 1, "fade")
        + _sub('<em>%.0f%%</em> 的花费都给了它 · 全场共 %d 个品类'
               % (share, len(cats)), 2)
        + _rant('你的胃，<br/>最偏向 <b>%s</b>' % top["name"], 3)
        + SPLIT
        + '<div data-anim="scale" data-beat="4" style="width:100%%">%s</div>' % donut
        + (_foot('紧随其后：%s' % legend, 5) if legend else "")
    )
    return _scene("category", 4, "品类偏好", inner, particles=12)


def scene_top_items(m):
    """心头好：条形图（生长）+ 一句数据白话。"""
    items = m["top_items"] or [{"name": "暂无数据", "count": 0, "spend": 0}]
    chart = charts.hbar_chart(
        [{"name": it["name"], "count": it["count"]} for it in items],
        formatter=lambda v: "%d 份" % v)
    top = items[0]
    total_count = sum(it["count"] for it in items)
    total_spend = sum(it["spend"] for it in items)
    inner = (
        _kicker("第五章 · 心头好", 0)
        + _hero(_count(top["count"], cls="acc", dur=1400, beat=1), 1, "rise", "份")
        + _sub('光这一样，就花掉 <em>¥%s</em>' % _num(top["spend"]), 2)
        + _rant('陪你最多的，<br/>是 <b>%s</b>' % top["name"], 3, "slide")
        + SPLIT
        + _box(chart, 4)
        + _foot('榜单前 %d 名合计 <b>%d</b> 份 · ¥%s'
                % (len(items), total_count, _num(total_spend)), 5)
    )
    return _scene("top_items", 5, "心头好", inner,
                  extra_class="wide-data", particles=12)


def scene_time_of_day(m):
    """时间线：时段×星期热力图 + 点题金句 + 数据卡。"""
    peak = m["peaks"]["time_of_day"]
    hm = m.get("heatmap") or {}
    pk = hm.get("peak") or {}
    inner = (
        _kicker("第六章 · 时间线", 0)
        + _sub('全天 <em>%d</em> 单里，有 <em>%d</em> 单挤在%s'
               % (hm.get("total") or 0, peak["count"], peak["label"]), 1)
        + _rant('你最爱在 <b>%s</b><br/>按下下单键' % peak["label"], 2, "slide")
        + SPLIT
        + '<div class="chart-narrow" data-anim="scale" data-beat="3">%s</div>'
        % charts.heatmap_chart(hm)
        + _tiles([
            _tile("最高频时段", peak["label"], "%d 单落在这里" % peak["count"],
                  True, 4),
            _tile("深夜下单", "%d 单" % m["fun"]["late_night_orders"],
                  "凌晨的快乐", False, 4),
            _tile("早餐时段", "%d 单" % m["fun"]["breakfast_orders"],
                  "一天从麦开始", False, 5),
        ], "three")
        + _foot('最热的一格是 <b>%s %s</b> · %d 单'
                % (pk.get("weekday", "—"),
                   str(pk.get("time", "")).split(" ")[0],
                   pk.get("count", 0)), 6)
    )
    return _scene("time_of_day", 6, "时间线", inner, particles=10)


def scene_weekday(m):
    """一周节律：柱状图 + 快乐日金句。"""
    wd = m["weekdays"]
    top = m["peaks"]["weekday"]
    total_orders = sum(r["count"] for r in wd) or 1
    inner = (
        _kicker("第七章 · 一周节律", 0)
        + _hero(_count(top["count"], dur=1300, beat=1), 1, "rise", "单")
        + _sub('全周共 <em>%d</em> 单 · 这一天是全周均值的 <em>%.1f</em> 倍'
               % (total_orders, top["count"] / (total_orders / 7.0)), 2)
        + _rant('<b>%s</b><br/>是你的快乐日' % top["label"], 3, "slide")
        + SPLIT
        + _box(charts.vbar_chart(wd), 4)
        + _foot('这天下了 <b>%d</b> 单，占全周的 <b>%.0f%%</b>'
                % (top["count"], top["count"] / total_orders * 100), 5)
    )
    return _scene("weekday", 7, "一周节律", inner,
                  extra_class="wide-data", particles=12)


def scene_story(m):
    """那些具体的日子：年度报告里真正让人「啊，那天」的部分。

    前面的屏都在讲总数，这一屏只讲**某一天**——
    第一单、最晚的一单、最长连续打卡，以及那天麦当劳正在搞什么活动。
    """
    st = m.get("story") or {}
    first = st.get("first") or {}
    latest = st.get("latest") or {}
    streak = st.get("streak") or {}
    moments = m.get("moments") or []
    lonely = st.get("lonely_items") or []

    # 优先用「第一单那天」的活动，没有就退而用命中到的第一条
    mm = None
    for x in moments:
        if x.get("date") == first.get("date"):
            mm = x
            break
    if mm is None and moments:
        mm = moments[0]

    parts = [
        _kicker("第八章 · 那些具体的日子", 0),
        _sub('第一单之后，你又来了 <em>%d</em> 次'
             % max(0, m["overview"]["total_orders"] - 1), 1),
        _rant('故事开始于<br/><b>%s</b> %s'
              % (first.get("date", "——"), first.get("time", "")), 2, "slide"),
        SPLIT,
        _tiles([
            _tile("第一单", first.get("item", "——"),
                  "%s · %s" % (first.get("weekday", ""), first.get("store", "")),
                  True, 3),
            _tile("最晚一单", latest.get("time", "——"),
                  "%s · %s" % (latest.get("date", ""), latest.get("item", "")),
                  False, 3),
            _tile("最长连续", "%d 天" % (streak.get("days") or 0),
                  ("%s 起" % streak["start"]) if streak.get("start") else "——",
                  False, 4),
            _tile("凌晨出没", "%d 单" % (st.get("midnight_orders") or 0),
                  "0–4 点的麦当劳", False, 4),
        ]),
    ]

    beat = 5
    if mm and mm.get("title"):
        parts.append(_line('<b>%s</b> 那天，麦当劳正在搞<br/>%s'
                           % (mm.get("date", ""), mm.get("title", "")), beat))
        beat += 1
    if lonely:
        parts.append(_foot('有 <b>%d</b> 样东西你只点过一次：%s'
                           % (st.get("lonely_total") or 0, "、".join(lonely)), beat))
    elif st.get("midnight_orders"):
        parts.append(_foot('凌晨下单 <b>%d</b> 次，麦门是你的深夜食堂'
                           % st["midnight_orders"], beat))
    return _scene("story", 8, "那些具体的日子", "".join(parts),
                  particles=18)


def scene_highlights(m):
    """高光时刻：一个大主角 + 若干备选。"""
    hl = m["highlight"]
    main, others = hl["main"], hl["others"]
    rows = "".join(
        _tile(c["title"], c["value"], c["note"], False, 4 + i)
        for i, c in enumerate(others))
    inner = (
        _kicker("第九章 · 高光时刻", 0)
        + _sub('翻遍 <em>%d</em> 单，挑出最想晒的这一笔'
               % m["overview"]["total_orders"], 1)
        + _rant('%s' % main["title"], 2, "slide")
        + _hero('<span class="hero-num sm acc wide">%s</span>' % main["value"],
                3, "rise")
        + _line('%s' % main["note"], 3)
        + SPLIT
        + _tiles(rows, _grid_cls(len(others)))
    )
    return _scene("highlights", 9, "高光时刻", inner, particles=20)


def scene_persona(m):
    """消费人格：人格名（超大）+ 雷达图 + 标签 + 解读。"""
    p = m["persona"]
    radar = m.get("radar") or []
    tags = "".join(
        '<span class="tag%s" data-anim="fade" data-beat="%d">%s</span>'
        % (" hot" if i == 0 else "", 5 + (i // 3), t["name"])
        for i, t in enumerate(p["tags"]))
    oth = "".join(
        '<span class="tag" data-anim="fade" data-beat="6">%s</span>' % k
        for k in p["keywords"])
    inner = (
        _kicker("第十章 · 消费人格", 0)
        + _sub('从 <em>%d</em> 单里读出来的你'
               % m["overview"]["total_orders"], 1)
        + _rant('测出来，你是<br/><span class="tilt">%s</span>' % p["main"],
                2, "scale")
        + SPLIT
        + '<div class="chart-narrow" data-anim="scale" data-beat="3">%s</div>'
        % charts.radar_chart(radar)
        + '<div class="tags" data-anim="fade" data-beat="5">%s</div>' % tags
        + _line(p["desc"], 5)
        + '<div class="tags" data-anim="fade" data-beat="6">%s</div>' % oth
    )
    return _scene("persona", 10, "消费人格", inner, particles=22)


def _coupon_line(cp):
    """尾声的券包一行：有券名就**列名字**，只有张数才退回计数。

    只报「还有 6 张券」读者其实无感——列出来才知道有没有想吃的。
    名字一律走**纯文本**（不包 <a>）：报告是单文件、零外链的，
    而且点心仪的券要去麦当劳 App，这个页面不该假装能点。
    """
    names = [n for n in (cp.get("claimable_names") or []) if n]
    if names:
        more = cp.get("claimable", len(names)) - len(names)
        tail = '，另有 <b>%d</b> 张未列' % more if more > 0 else ""
        return ('<br/>还有 <b>%d</b> 张券在麦麦省等你领：%s%s'
                % (cp.get("claimable", len(names)),
                   "、".join(names), tail))
    if cp.get("claimable"):
        return '<br/>还有 <b>%d</b> 张券在麦麦省等你领' % cp["claimable"]
    return ""


def scene_outro(m):
    """尾声：总结数字 + 权益现状（积分/券名）+ 重新开始。"""
    ov, per = m["overview"], m["period"]
    acct = m.get("account")
    cp = m.get("coupons") or {}

    extra = ""
    if acct and (acct.get("available") or acct.get("accumulative")):
        extra += ('<br/>%s 余额 <b>%s</b>，累计攒过 <b>%s</b>'
                  % (acct.get("currency") or "积分",
                     _num(acct.get("available", 0)),
                     _num(acct.get("accumulative", 0))))
    extra += _coupon_line(cp)

    inner = (
        _kicker("尾声 · %s" % per["year"], 0)
        + _rant('感谢这一年，<br/>有<b>麦门</b>陪你', 1, "slide")
        + _line('<b>%d</b> 次相遇 · <b>¥%s</b> 投入 · <b>%s</b> kcal 的快乐<br/>'
                '%s ~ %s%s'
                % (ov["total_orders"], _num(ov["total_spend"]),
                   "{:,}".format(ov["total_calories"]),
                   per["first_date"], per["last_date"], extra), 2)
        + '<div class="btn-row" data-anim="fade" data-beat="3">'
          '<button class="btn" type="button" id="btnPosterEnd">'
          '⬇ 生成分享卡片</button>'
          '<button class="btn ghost" type="button" id="btnReplayEnd" '
          'onclick="McWrapped.reset()">↺ 重新翻阅</button>'
          '<button class="btn ghost" type="button" id="btnReplay" '
          'onclick="McWrapped.replay()">⟳ 重播本屏</button>'
          '<button class="btn ghost" type="button" id="btnPrint" '
          'onclick="window.print()">🖨 存为 PDF</button>'
          '</div>'
    )
    return _scene("outro", 11, "尾声", inner, particles=24)


# ---------------------------------------------------------------- 空态


def scene_empty(m):
    """订单为空时的优雅引导屏（而不是一片 0）。

    这一屏同时承担「授权说明」的职责：真正的授权动作发生在**终端**——
    把 MCP Token 交给本机脚本，而不是交给这个网页（网页是静态单文件，
    没有后端可承接凭据，也不该承接）。所以三步里必须写清 export 那一步，
    否则用户会以为要在页面上登录。
    """
    inner = (
        _kicker(C.APP_NAME, 0)
        + _rant('你的麦门故事，<br/>还没开始书写', 1, "slide")
        + _line('没有检测到麦当劳历史订单。三步在本机生成你自己的年度报告：', 2)
        + _tiles([
            _tile("STEP 01", "配置 MCP Token",
                  "open.mcd.cn/mcp 激活后：<br/>export MCD_MCP_TOKEN=你的Token",
                  True, 3),
            _tile("STEP 02", "拉取真实订单",
                  "python scripts/fetch_orders.py all", False, 4),
            _tile("STEP 03", "生成报告",
                  "python scripts/generate_report.py orders.json", False, 4),
        ], "one")
        + _foot('授权发生在你的终端里：Token 只喂给本机脚本，'
                '不会写进这份 HTML，也不会离开这台电脑', 5)
        + _foot('当前展示的示例报告基于演示数据', 6)
    )
    return _scene("empty", 0, "空态", inner, extra_class="scene-cover",
                  particles=14)


# ---------------------------------------------------------------- 装配


#: 需要「拱形窗」构图的屏。
#: 参照掘金年度报告的做法：内容装在中央一个拱门里，背景在窗外照常铺开。
#: 封面 / 尾声 / 空态**不加**拱窗——它们是整屏宣言，需要满幅呼吸。
ARCHED_SCENES = {
    "overview", "spend", "calories", "category", "top_items",
    "time_of_day", "weekday", "story", "highlights", "persona",
}

#: 拱窗取红色描边的屏（其余取金色）。金红交替，和背景构图的主色呼应。
#: 用 class 而不是 CSS 的 [data-scene="…"] 选择器——data-scene 只属于 section，
#: 混进 CSS 会让「按 data-scene 提取场景列表」的代码/测试被污染。
WIN_RED_SCENES = {"overview", "calories", "top_items", "weekday", "highlights"}


def _scene(key, chapter_no, chapter_name, inner, extra_class="",
           particles=0):
    """组装一屏（含麦当劳装饰层、粒子宿主、装饰插画）。

    图层（自下而上）：
      .aura（粒子宿主，模糊光晕）→ .backdrop.bd-<key>（**每屏不同的背景构图**）
      → .grain/.vignette（纹理，全局恒定）→ .art（品牌插画）→ .scene-inner（内容）

    纹理层保持全局一致，是「同一套主题」的锚；
    背景构图每屏换，是「翻页有新鲜感」的来源。
    插画只出现一次：放在内容层之下、纹理之上，避免重复绘制。
    """
    art_html = media.art_html(key)
    if key in ARCHED_SCENES:
        extra_class = (extra_class + " arched").strip()
    if key in WIN_RED_SCENES:
        extra_class = (extra_class + " win-red").strip()
    # 带分栏标记的屏：包成左右两栏。窄屏靠 CSS 的 display:contents 让这两层
    # 失效（见 deck.css），所以这份 DOM 在两套版式下都成立。
    inner_cls = "scene-inner"
    if SPLIT in inner:
        lead, data = inner.split(SPLIT, 1)
        inner = ('<div class="col col-lead">%s</div>'
                 '<div class="col col-data">%s</div>' % (lead, data))
        inner_cls += " cols"
    return ('<section class="scene %s" data-scene="%s" data-chapter="%d" '
            'data-chapter-name="%s" data-particles="%d" '
            'aria-hidden="true" role="group" aria-label="%s">'
            '<div class="aura" aria-hidden="true"></div>'
            '%s'
            '<div class="grain" aria-hidden="true"></div>'
            '<div class="vignette" aria-hidden="true"></div>'
            '%s'
            '<div class="%s">%s</div>'
            '</section>' % (extra_class, key, chapter_no, chapter_name,
                            particles, chapter_name,
                            _backdrop(key), art_html, inner_cls, inner))


#: 场景顺序 = 叙事顺序。改这里即可调整/裁剪章节。
SCENE_ORDER = [
    ("cover", scene_cover),
    ("overview", scene_overview),
    ("spend", scene_spend),
    ("calories", scene_calories),
    ("category", scene_category),
    ("top_items", scene_top_items),
    ("time_of_day", scene_time_of_day),
    ("weekday", scene_weekday),
    ("story", scene_story),
    ("highlights", scene_highlights),
    ("persona", scene_persona),
    ("outro", scene_outro),
]


def render_scenes(model, enabled=None):
    """产出所有场景 HTML（按 SCENE_ORDER 顺序）。

    ``enabled`` 语义（明确区分「没传」和「传了但没列」）：
    - ``None``        → 全部开启；
    - 传 dict         → **该 dict 即权威白名单**，未出现的场景一律关闭。
      这样 ``{"cover": True, "outro": True}`` 才会真的只出两屏。
    """
    if model is None:
        return [scene_empty(None)]

    parts = []
    for key, fn in SCENE_ORDER:
        if enabled is not None and not enabled.get(key, False):
            continue
        try:
            parts.append(fn(model))
        except Exception as exc:  # noqa: BLE001
            # 单屏渲染失败不应让整份报告崩掉
            parts.append(_scene(key, 0, "!",
                                '<div class="line">该章节渲染失败：%s</div>'
                                % str(exc).replace("<", "&lt;")))
    return parts
