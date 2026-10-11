# -*- coding: utf-8 -*-
"""图表层：内联 SVG 图表（零依赖，颜色走 CSS 变量以随主题重着色）。

每个图表都自带**入场动画钩子**，与 ``motion_js`` 通过 data-* 契约对接：

- 折线/面积：``data-anim="draw"`` + ``--len``（JS 用 getTotalLength 补精确值）
- 横向条形：``data-anim="grow"``（scaleX 0→1）
- 环形：``.donut-seg`` + ``data-len`` / ``data-circ``（JS 算描出偏移）
- 网格/坐标轴：``data-anim="fade"``

单位与格式化都在本层处理，调用方传数字即可。
"""
import math

from .theme import CHART_PALETTE


def _fmt(v, unit=""):
    if v >= 10000:
        return "%.1f万" % (v / 10000)
    if v >= 1000:
        return "{:,}".format(int(round(v)))
    return "%g" % round(v, 1)


#: 「宽而扁」的图（折线 / 横向条形 / 柱状）内部字号与线宽的换算系数。
#:
#: 为什么不是 1:1：这几张图的 ``viewBox`` 宽 720，而 CSS 把它们放进**半栏**
#: 渲染（手机 ≈ 290px、桌面 ≈ 430px），缩放系数只有 0.6 上下。
#: 按设计稿直觉写的 ``font-size="10"``，落到屏幕上只剩 6px —— 这就是
#: 「右边的图太小太糊」的根因。所有图内尺寸统一乘它，10 → 18，
#: 渲染后回到 11px 左右，才和页面上其他正文是同一个量级。
#:
#: 只给 viewBox 宽 720 的图用。雷达(400) / 热力图(≈363) / 环形(260) 的
#: viewBox 与渲染尺寸本来就接近 1:1，套这个系数会把字撑爆。
TS = 1.8


def _fs(px):
    """设计稿直觉字号 → viewBox 字号。见 ``TS``。"""
    return round(px * TS, 1)


#: 预算虚线允许高过最高数据点的倍数上限。
BASELINE_MAX_RATIO = 1.25


def shows_baseline(series, baseline, ratio=BASELINE_MAX_RATIO):
    """值不值得画那条预算虚线。

    预算远高于每一周时**不该画**：它会把折线压成贴着底边的一条直线，
    而且「0 周超标」是句废话。实测固定 7,000 kcal 周预算 vs 某份数据最高
    4,817，线高高挂在天花板上（被直接问过「你这个周预算也太高了」）。
    这时把两个数都交给脚注说清楚：最高一周多少、预算多少。

    只有预算落到「离最高一周 25% 以内」才画 —— 那种情况下它才真的是
    一条「你快碰到了」的参考线。
    """
    if not series or not baseline:
        return False
    return baseline <= max(series) * ratio


# ---------------------------------------------------------------- 折线 / 面积
def line_chart(series, labels, baseline=None, unit="", height=250, accent="var(--accent)"):
    """周趋势折线 + 渐变面积 + 可选基准虚线。"""
    W, H = 720, height
    # 左边距按放大的刻度字号留（"8,370" 在 18px 下约 50 单位宽）
    pl, pr, pt, pb = 68, 20, 26, 46
    iw, ih = W - pl - pr, H - pt - pb
    n = len(series)
    if n == 0:
        return ('<svg viewBox="0 0 %d %d" class="chart" role="img" aria-label="暂无数据">'
                '<text x="%d" y="%d" fill="var(--muted)" font-size="13" '
                'text-anchor="middle">暂无趋势数据</text></svg>' % (W, H, W // 2, H // 2))

    # Y 轴只由**数据**定标；预算线只有在"离数据不远"时才参与（见 shows_baseline）。
    # 早先是 `max(series + [baseline])`，一条高预算就能把折线压到贴着底边。
    draw_base = shows_baseline(series, baseline)
    top = max(series) or 1
    if draw_base:
        top = max(top, baseline)
    maxv = top * 1.18
    step = iw / max(n - 1, 1)

    pts = []
    for i, v in enumerate(series):
        pts.append((pl + step * i, pt + ih - (v / maxv) * ih))

    # 网格与 Y 轴刻度（淡入）
    grid = ""
    for g in range(5):
        gy = pt + ih - (g / 4) * ih
        grid += ('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="var(--grid)" '
                 'stroke-width="1.4" data-anim="fade" data-anim-delay="%d"/>'
                 % (pl, gy, W - pr, gy, 60 + g * 40))
        grid += ('<text x="%d" y="%.1f" fill="var(--faint)" font-size="%s" '
                 'text-anchor="end">%s</text>'
                 % (pl - 10, gy + 6, _fs(10), _fmt((g / 4) * maxv)))

    poly = " ".join("%.1f,%.1f" % p for p in pts)
    area_d = "M%.1f,%.1f L%s L%.1f,%.1f Z" % (pts[0][0], pt + ih, poly, pts[-1][0], pt + ih)
    line_d = "M" + " L".join("%.1f,%.1f" % p for p in pts)

    # 基准线（预算虚线）。这条线是**参考线**，不是数据序列：
    # 用 --warn 而不是 --accent，任何主题下都不会和折线糊在一起。
    base = ""
    if draw_base:
        by = pt + ih - (baseline / maxv) * ih
        # 预算贴着图顶时，标签翻到线下方，否则会被裁掉
        ly = by - 10 if by - 10 > pt + 14 else by + 24
        base = ('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="var(--warn)" '
                'stroke-width="2.6" stroke-dasharray="13 9" data-anim="fade" '
                'data-anim-delay="500"/>'
                '<text x="%d" y="%.1f" fill="var(--warn)" font-size="%s" '
                'font-weight="700" data-anim="fade" data-anim-delay="560">'
                '周预算 %s</text>'
                % (pl, by, W - pr, by, pl + 6, ly, _fs(10), _fmt(baseline)))

    # X 轴标签（抽稀，避免重叠）
    xl = ""
    lab_step = max(1, math.ceil(n / 7))
    for i, lab in enumerate(labels):
        if i % lab_step != 0 and i != n - 1:
            continue
        x = pl + step * i
        anchor = "start" if i == 0 else ("end" if i == n - 1 else "middle")
        xl += ('<text x="%.1f" y="%d" fill="var(--faint)" font-size="%s" '
               'text-anchor="%s">%s</text>' % (x, H - 16, _fs(10), anchor, lab))

    dots = "".join(
        '<circle cx="%.1f" cy="%.1f" r="5.5" fill="%s" data-anim="scale" '
        'data-anim-delay="%d"/>' % (p[0], p[1], accent, 900 + i * 55)
        for i, p in enumerate(pts))

    max_idx = series.index(max(series))
    mark = ('<circle cx="%.1f" cy="%.1f" r="9" fill="none" stroke="var(--warn)" '
            'stroke-width="3.4" opacity=".85" data-anim="scale" data-anim-delay="1200"/>'
            % (pts[max_idx][0], pts[max_idx][1])) if n > 1 else ""

    return (
        '<svg viewBox="0 0 %d %d" class="chart" role="img" aria-label="趋势折线图">'
        '<defs><linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="%s" stop-opacity=".30"/>'
        '<stop offset="1" stop-color="%s" stop-opacity="0"/>'
        '</linearGradient></defs>'
        '%s%s'
        '<path d="%s" fill="url(#areaGrad)" data-anim="fade" data-anim-delay="620"/>'
        '<path d="%s" fill="none" stroke="%s" stroke-width="4.2" stroke-linecap="round" '
        'stroke-linejoin="round" data-anim="draw" data-anim-delay="260" '
        'style="--dur:1.5s"/>'
        '%s%s%s'
        '</svg>' % (W, H, accent, accent, grid, base, area_d, line_d, accent,
                    mark, dots, xl))


# ---------------------------------------------------------------- 环形
def donut_chart(rows, value_key="spend", center_label="总花费", unit="¥"):
    """品类占比环形 + 图例。rows: [{'name','spend','calories','count'}]"""
    total = sum(r.get(value_key, 0) for r in rows) or 1
    cx, cy, r = 130, 130, 88
    sw = 30
    circ = 2 * math.pi * r

    segs, legend = "", ""
    offset = 0.0
    for i, row in enumerate(rows):
        val = row.get(value_key, 0)
        frac = val / total
        length = frac * circ
        color = CHART_PALETTE[i % len(CHART_PALETTE)]
        segs += ('<circle class="donut-seg" cx="%d" cy="%d" r="%d" fill="none" '
                 'stroke="%s" stroke-width="%d" stroke-linecap="butt" '
                 'stroke-dasharray="%.2f %.2f" stroke-dashoffset="%.2f" '
                 'transform="rotate(-90 %d %d)" '
                 'data-len="%.2f" data-circ="%.2f" data-name="%s"/>'
                 % (cx, cy, r, color, sw, length, circ - length, -offset,
                    cx, cy, length, circ, row["name"]))
        offset += length
        legend += (
            '<div class="legend-row" data-anim="fade" data-anim-delay="%d">'
            '<span class="legend-dot" style="background:%s"></span>'
            '<span>%s</span>'
            '<span class="legend-val">%s%s · %.0f%%</span>'
            '</div>' % (420 + i * 90, color, row["name"], unit, _fmt(val),
                        frac * 100))

    center = ('<text x="%d" y="%d" fill="var(--text)" font-size="26" font-weight="800" '
              'text-anchor="middle" data-anim="scale" data-anim-delay="900">%s%s</text>'
              '<text x="%d" y="%d" fill="var(--muted)" font-size="11" '
              'text-anchor="middle">%s</text>'
              % (cx, cy - 2, unit, _fmt(total), cx, cy + 20, center_label))

    # 环形图与图例的尺寸/间距全部交给 deck.css：
    # 行内样式会挡住桌面版式的覆盖（行内 > 样式表），而桌面与手机用的是
    # 两套设计值，必须能在 CSS 里分别指定。
    return (
        '<div class="donut-wrap">'
        '<svg viewBox="0 0 260 260" class="chart donut-svg" '
        'role="img" aria-label="品类占比环形图" data-donut="1">'
        '<circle cx="%d" cy="%d" r="%d" fill="none" stroke="var(--grid)" '
        'stroke-width="%d" data-anim="fade"/>'
        '%s%s</svg>'
        '<div class="legend">%s</div>'
        '</div>' % (cx, cy, r, sw, segs, center, legend))


# ---------------------------------------------------------------- 横向条形
def hbar_chart(rows, unit="", formatter=None, max_rows=None):
    """横向条形排行。rows: [{'name'/'label','count'/'value'}]"""
    if max_rows:
        rows = rows[:max_rows]
    if not rows:
        return '<svg viewBox="0 0 720 60" class="chart"></svg>'

    #: 行距。**这是这张图的"高度旋钮"**，不是排版偏好：
    #: 右栏的图按 viewBox 等比缩放，图高完全由「行距 × 行数」决定。
    #: 行距 46 时 5 行的图在桌面只渲染出 ~186px，而同屏的文案栏有 ~383px ——
    #: 右栏于是上下各空出 ~56px，肉眼就是「右边空位太多、图太小」。
    #: 72 让 5 行的图 ≈ 满栏高（与文案栏齐平），4~5 行都在 ±8% 内。
    W, rh, top, bottom = 720, 72, 16, 16
    bar_h = 38                     # 胶囊条：r = bar_h / 2
    pl, pr = 12, 104
    H = top + len(rows) * rh + bottom
    vals = [r.get("value", r.get("count", 0)) for r in rows]
    maxv = max(vals) or 1
    # 名称列按放大后的字号留宽：中文名 6 字 ≈ 130 单位，再留一点余量
    bar_x = pl + 152
    bar_w = W - bar_x - pr

    body = ""
    for i, row in enumerate(rows):
        label = row.get("name", row.get("label", ""))
        val = row.get("value", row.get("count", 0))
        y = top + i * rh
        bar_y = y + (rh - bar_h) / 2
        # 文字基线：条带视觉中心下方约 0.36em（CJK/数字的视觉重心）
        base = bar_y + bar_h / 2 + 7
        w = max(2.0, bar_w * (val / maxv))
        color = CHART_PALETTE[i % len(CHART_PALETTE)]
        text = formatter(val) if formatter else "%s%s" % (unit, _fmt(val))
        body += (
            '<text x="%d" y="%.1f" fill="var(--text)" font-size="%s" '
            'data-anim="fade" data-anim-delay="%d">%s</text>'
            '<rect x="%d" y="%.1f" width="%.1f" height="%d" rx="%d" fill="%s" '
            'fill-opacity=".92" data-anim="grow" data-anim-delay="%d" '
            'style="--dur:.9s" transform-origin="%dpx %.1fpx"/>'
            '<text x="%d" y="%.1f" fill="var(--muted)" font-size="%s" '
            'font-weight="700" text-anchor="end" data-anim="fade" '
            'data-anim-delay="%d">%s</text>'
            % (pl, base, _fs(12), 120 + i * 80, label,
               bar_x, bar_y, w, bar_h, bar_h // 2, color, 180 + i * 90,
               bar_x, bar_y + bar_h / 2,
               W - 8, base, _fs(11), 620 + i * 60, text))
    return ('<svg viewBox="0 0 %d %d" class="chart" role="img" aria-label="排行条形图">'
            '%s</svg>' % (W, H, body))


# ---------------------------------------------------------------- 柱状（星期）
def vbar_chart(rows, unit="", highlight_max=True):
    """纵向柱状图，用于「周几最常来」这类少量分桶。"""
    n = len(rows)
    if not n:
        return '<svg viewBox="0 0 720 200" class="chart"></svg>'
    # 高度和 hbar_chart 一样是「撑满数据栏」的旋钮：H=240 时 7 根柱子在桌面
    # 只渲染出 ~179px，而同屏文案栏有 ~350px，右栏上下就空出一大截。
    W, H = 720, 400
    pl, pr, pt, pb = 30, 30, 56, 60
    iw, ih = W - pl - pr, H - pt - pb
    vals = [r.get("count", r.get("value", 0)) for r in rows]
    maxv = max(vals) or 1
    slot = iw / n
    bw = min(76.0, slot * 0.66)
    max_i = vals.index(max(vals)) if highlight_max else -1

    body = ""
    for i, row in enumerate(rows):
        v = vals[i]
        h = max(2.0, ih * (v / maxv))
        x = pl + slot * i + (slot - bw) / 2
        y = pt + ih - h
        on = (i == max_i)
        # 非最高柱不能拿 --panel-2 当填充：亮色主题下它是 #FFF3E0，
        # 铺在 .chart-box 的白色底上等于看不见（深色下也几乎一样）。
        # 用一层低透明度的 --muted，两个主题下都是"明显在场但不抢戏"的暖灰。
        # 也要注意变量名是 --panel-2（主题键 panel_2），写成 --panel2 会取到
        # 非法值，fill 回落到继承黑——柱身直接变成一排黑块。
        color = "var(--accent)" if on else "var(--muted)"
        opacity = "1" if on else ".32"
        stroke = "none" if on else "var(--border)"
        body += (
            '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="14" fill="%s" '
            'fill-opacity="%s" stroke="%s" data-anim="grow" data-anim-delay="%d" '
            'style="--dur:.8s" transform-origin="%.1fpx %.1fpx"/>'
            '<text x="%.1f" y="%.1f" fill="%s" font-size="%s" font-weight="700" '
            'text-anchor="middle" data-anim="fade" data-anim-delay="%d">%s</text>'
            '<text x="%.1f" y="%d" fill="var(--muted)" font-size="%s" '
            'text-anchor="middle">%s</text>'
            % (x, y, bw, h, color, opacity, stroke, 180 + i * 70, x, y + h,
               x + bw / 2, y - 12, "var(--accent)" if on else "var(--muted)",
               _fs(11), 520 + i * 60, _fmt(v),
               x + bw / 2, H - 26, _fs(10), row.get("label", "")))
    return ('<svg viewBox="0 0 %d %d" class="chart" role="img" aria-label="柱状图">'
            '%s</svg>' % (W, H, body))


# ---------------------------------------------------------------- 雷达
def radar_chart(dims, accent="var(--accent)"):
    """人格雷达：把消费习惯画成一张「形状」——形状本身就有人格感。

    dims: [{'label','value'(0~100),'raw'}]
    """
    n = len(dims)
    if n < 3:
        return ('<svg viewBox="0 0 400 320" class="chart" role="img" '
                'aria-label="维度不足，无法绘制雷达图"></svg>')

    W, H = 400, 320
    cx, cy, r = W / 2.0, 152.0, 88.0
    vals = [max(0, min(100, d.get("value", 0))) for d in dims]

    def _ring(scale):
        return [(cx + r * scale * math.cos(-math.pi / 2 + 2 * math.pi * i / n),
                 cy + r * scale * math.sin(-math.pi / 2 + 2 * math.pi * i / n))
                for i in range(n)]

    def _poly(pts):
        return " ".join("%.1f,%.1f" % p for p in pts)

    grid = ""
    for g, delay in ((0.25, 60), (0.5, 100), (0.75, 140), (1.0, 180)):
        grid += ('<polygon points="%s" fill="none" stroke="var(--grid)" '
                 'stroke-width="1" data-anim="fade" data-anim-delay="%d"/>'
                 % (_poly(_ring(g)), delay))

    axes = ""
    for i in range(n):
        p = _ring(1.0)[i]
        axes += ('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="var(--grid)" '
                 'stroke-width="1" data-anim="fade" data-anim-delay="%d"/>'
                 % (cx, cy, p[0], p[1], 200 + i * 40))

    # 实际形状：值太小时留 4% 半径，避免退化成一个点看不见
    shape = _ring(1.0)
    pts = []
    for i, v in enumerate(vals):
        ang = -math.pi / 2 + 2 * math.pi * i / n
        rad = r * max(0.04, v / 100.0)
        pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))

    dots = "".join(
        '<circle cx="%.1f" cy="%.1f" r="4.2" fill="%s" data-anim="scale" '
        'data-anim-delay="%d"/>' % (p[0], p[1], accent, 760 + i * 70)
        for i, p in enumerate(pts))

    labels = ""
    for i, d in enumerate(dims):
        p = _ring(1.34)[i]
        anchor = "middle"
        if p[0] > cx + 8:
            anchor = "start"
        elif p[0] < cx - 8:
            anchor = "end"
        labels += (
            '<text x="%.1f" y="%.1f" text-anchor="%s" font-size="12" '
            'fill="var(--muted)" data-anim="fade" data-anim-delay="%d">'
            '%s <tspan fill="var(--text)" font-weight="800">%d</tspan></text>'
            % (p[0], p[1] + 4, anchor, 920 + i * 70, d["label"], d["value"]))

    return (
        '<svg viewBox="0 0 %d %d" class="chart" role="img" aria-label="消费人格雷达图">'
        '<defs><radialGradient id="radarFill" cx="50%%" cy="50%%" r="50%%">'
        '<stop offset="0" stop-color="%s" stop-opacity=".45"/>'
        '<stop offset="1" stop-color="%s" stop-opacity=".14"/>'
        '</radialGradient></defs>'
        '%s%s'
        '<polygon points="%s" fill="url(#radarFill)" stroke="%s" stroke-width="2.4" '
        'stroke-linejoin="round" data-anim="draw" data-anim-delay="320" '
        'style="--dur:1.2s"/>'
        '%s%s'
        '</svg>' % (W, H, accent, accent, grid, axes, _poly(pts), accent, dots, labels))


# ---------------------------------------------------------------- 热力图
def heatmap_chart(hm, cell=42, gap=3, accent="var(--accent)"):
    """时段 × 星期密度热力图：回答「周三深夜是不是你的固定节目」。

    hm: {'rows':[早,午,..], 'cols':[周一..周日], 'grid':[[..]*cols]*rows, 'max':n}
    """
    rows = hm.get("rows") or []
    cols = hm.get("cols") or []
    grid = hm.get("grid") or []
    mx = hm.get("max") or 1
    if not rows or not cols:
        return ('<svg viewBox="0 0 400 120" class="chart" role="img" '
                'aria-label="暂无热力数据"></svg>')

    pad_l, pad_t = 40, 28
    W = pad_l + len(cols) * (cell + gap) + 8
    H = pad_t + len(rows) * (cell + gap) + 8

    head = "".join(
        '<text x="%.1f" y="%d" fill="var(--faint)" font-size="11" '
        'text-anchor="middle" data-anim="fade" data-anim-delay="%d">%s</text>'
        % (pad_l + j * (cell + gap) + cell / 2.0, pad_t - 9, 60 + j * 40, c)
        for j, c in enumerate(cols))

    body = ""
    for i, rname in enumerate(rows):
        y = pad_t + i * (cell + gap)
        body += ('<text x="%d" y="%.1f" fill="var(--muted)" font-size="12" '
                 'text-anchor="end" data-anim="fade" data-anim-delay="%d">%s</text>'
                 % (pad_l - 8, y + cell / 2.0 + 4, 120 + i * 50,
                    str(rname).split(" ")[0]))
        line = grid[i] if i < len(grid) else []
        for j in range(len(cols)):
            v = line[j] if j < len(line) else 0
            x = pad_l + j * (cell + gap)
            op = 0.08 + 0.82 * (v / mx) if v else 0.05
            body += (
                '<rect x="%.1f" y="%.1f" width="%d" height="%d" rx="8" fill="%s" '
                'fill-opacity="%.2f" stroke="var(--border)" stroke-opacity=".5" '
                'data-anim="scale" data-anim-delay="%d" style="--dur:.55s" '
                'transform-origin="%.1fpx %.1fpx"/>'
                % (x, y, cell, cell, accent, op, 200 + (i * len(cols) + j) * 26,
                   x + cell / 2.0, y + cell / 2.0))
            if v:
                body += ('<text x="%.1f" y="%.1f" fill="var(--text)" font-size="12" '
                         'font-weight="700" text-anchor="middle" data-anim="fade" '
                         'data-anim-delay="%d">%d</text>'
                         % (x + cell / 2.0, y + cell / 2.0 + 4,
                            420 + (i * len(cols) + j) * 26, v))

    return ('<svg viewBox="0 0 %d %d" class="chart" role="img" '
            'aria-label="时段与星期热力图">%s%s</svg>' % (W, H, head, body))


# ---------------------------------------------------------------- 进度条组
def progress_rows(rows, unit=""):
    """时段分布用的横向进度条（比条形图更紧凑）。"""
    total = sum(r.get("count", 0) for r in rows) or 1
    maxv = max((r.get("count", 0) for r in rows), default=1) or 1
    body = ""
    for i, row in enumerate(rows):
        v = row.get("count", 0)
        pct = v / maxv * 100
        share = v / total * 100
        body += (
            '<div class="prow" data-anim="fade" data-anim-delay="%d">'
            '<span class="prow-label">%s</span>'
            '<span class="prow-track"><i style="width:%.1f%%;'
            'background:%s"></i></span>'
            '<span class="prow-val">%d 单 · %.0f%%</span>'
            '</div>'
            % (140 + i * 90, row.get("label", ""), pct,
               CHART_PALETTE[i % len(CHART_PALETTE)], v, share))
    return '<div class="prows">%s</div>' % body
