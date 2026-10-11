# -*- coding: utf-8 -*-
"""领域层：聚合与指标（**纯函数，无 IO、无全局状态**）。

输入 orders.json 的原始 dict，输出 model dict（前后端唯一契约）。
所有阈值/预算/分类关键词来自 ``config``，本模块只负责算。
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from .._schema import SCHEMA_VERSION
from .. import config as C

# --------------------------------------------------------------- 基础解析

#: 支持的时间格式。ingest 层已把 MCP 的 createTime 归一成第一种，
#: 这里额外兼容手工编辑 / 第三方导出的数据。
DT_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y年%m月%d日 %H:%M",
)


def parse_dt(s):
    """宽容地解析时间字符串，失败返回 None。"""
    if not isinstance(s, str) or not s.strip():
        return None
    s = s.strip()
    for fmt in DT_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _pick(d, *keys, **kw):
    """按顺序取第一个非空值：同时兼容归一化字段与 MCP 原生字段。"""
    default = kw.get("default", "")
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return default


def _as_int(v, default=1):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    return n if n > 0 else default


def _as_float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def categorize(name):
    """按关键词把单品名归类。规则见 config.CATEGORY_RULES。"""
    n = name or ""
    for label, keywords in C.CATEGORY_RULES:
        if any(k in n for k in keywords):
            return label
    return C.CATEGORY_FALLBACK


def week_start(d):
    """该日期所在周的周一，**归零到当天 00:00**。

    归零这一步不是洁癖：``_weekly`` 直接拿它当分桶键，而订单时间带时分秒 ——
    不归零的话「同一个周一的 12:30」和「同一个周一的 18:00」会是两个桶。
    实测后果：57 天的样例数据被切成 **38 个"周"**，每周只剩一两单、热量被
    摊薄成两三百，于是折线图的周预算虚线看上去高得离谱（5.76 倍于最高值），
    横轴标签还会重复（「8/17」出现 4 次）、抽稀后间隔不齐，像"按天画却标了周"。
    """
    d = d.replace(hour=0, minute=0, second=0, microsecond=0)
    return d - timedelta(days=d.weekday())


def time_bucket(hour):
    """把小时映射到 config.TIME_BUCKETS 里的标签。"""
    for label, start, end in C.TIME_BUCKETS:
        if start <= end:
            if start <= hour <= end:
                return label
        elif hour >= start or hour <= end:  # 跨零点
            return label
    return C.TIME_BUCKETS[-1][0]


def build_nutrition_map(data):
    """{单品名: kcal}；无法解析的记为 None（保持「匹配不上」与「0 热量」可区分）。"""
    out = {}
    for row in data.get("nutrition", []) or []:
        if not isinstance(row, dict):
            continue
        name = row.get("productName") or row.get("name")
        if not name:
            continue
        raw = row.get("energyKcal")
        try:
            out[name] = float(raw)
        except (TypeError, ValueError):
            out[name] = None
    return out


# --------------------------------------------------------------- 归一化

def _combo_kcal(combo, nutri):
    """套餐子项的热量合计。子项也匹配不到营养表时记 0（宁可少算，不瞎编）。"""
    total = 0.0
    for c in combo:
        if not isinstance(c, dict):
            continue
        unit = nutri.get(str(c.get("name", "") or ""))
        if isinstance(unit, (int, float)):
            total += unit * _as_int(c.get("qty"), 1)
    return total


def _combo_category(combo):
    """套餐子项的品类：取第一个能归上类的子项。"""
    for c in combo:
        if not isinstance(c, dict):
            continue
        cat = categorize(str(c.get("name", "") or ""))
        if cat != C.CATEGORY_FALLBACK:
            return cat
    return C.CATEGORY_FALLBACK


def _resolve_item(name, qty, combo, nutri):
    """单品的 (热量, 品类)。

    套餐名（如「巨无霸套餐」）在营养表里查不到，此时回退到 ``comboItemList``
    子项累加——否则「套餐里的薯条凭空消失」，热量与品类统计都会失真。
    """
    unit = nutri.get(name)
    kcal = unit * qty if isinstance(unit, (int, float)) else _combo_kcal(combo, nutri)
    category = categorize(name)
    if category == C.CATEGORY_FALLBACK:
        category = _combo_category(combo)
    return kcal, category


def _ensure_prices(items, total):
    """单品价缺失时按件数分摊订单总额，保证品类占比 / TOP 榜不会清一色归零。

    ``order-list`` 不返回单品价。正常情况下由 ``ingest.allocate_prices`` 分摊，
    但若数据绕过了 ingest 层直接进来，这里兜底补上——宁可是估算值，也不要让图表空掉。
    """
    if total <= 0 or not items:
        return items
    if sum(it["price"] * it["qty"] for it in items) > 0:
        return items
    units = sum(max(1, it["qty"]) for it in items)
    per = round(total / units, 2)
    for it in items:
        it["price"] = per
    return items


def normalize_orders(data, nutri):
    """orders.json → [{dt, hour, week, total, calories, items[]}]，跳过时间非法的单。

    字段名**双读**：既认归一化结构（``datetime/items/name/qty``），也认 MCP 原生结构
    （``createTime/orderProductList/productName/quantity``）。这样即使不经过
    ingest 层，直接把 MCP 返回丢进来也能算出正确结果，杜绝两层之间的字段断层。
    """
    orders = []
    for raw in data.get("orders", []) or []:
        if not isinstance(raw, dict):
            continue
        dt = parse_dt(str(_pick(raw, "datetime", "createTime")))
        if dt is None:
            continue
        items, cal = [], 0.0
        for it in raw.get("items") or raw.get("orderProductList") or []:
            if not isinstance(it, dict):
                continue
            name = str(_pick(it, "name", "productName"))
            if not name:
                continue
            qty = _as_int(_pick(it, "qty", "quantity"), 1)
            price = _as_float(it.get("price"), 0.0)
            combo = it.get("combo") or it.get("comboItemList") or []
            kcal, category = _resolve_item(name, qty, combo, nutri)
            cal += kcal
            items.append({
                "name": name, "qty": qty, "price": price,
                "category": category, "calories": kcal,
            })
        total = _as_float(raw.get("total") or raw.get("realTotalAmount"), 0.0)
        _ensure_prices(items, total)
        # channel 不回退到 orderType：未识别的编码（如 "1"/"2"）留空，
        # 否则会被误算成外卖，污染「外送率」。
        orders.append({
            "id": str(_pick(raw, "order_id", "orderId")),
            "dt": dt, "hour": dt.hour, "week": week_start(dt),
            "channel": str(_pick(raw, "channel")),
            "store": str(_pick(raw, "store", "storeName")),
            "total": total, "calories": cal, "items": items,
        })
    return orders


# --------------------------------------------------------------- 指标

def _weekly(orders):
    acc = defaultdict(lambda: {"cal": 0.0, "spend": 0.0, "n": 0})
    for o in orders:
        w = acc[o["week"]]
        w["cal"] += o["calories"]
        w["spend"] += o["total"]
        w["n"] += 1
    keys = sorted(acc)
    return [
        {
            "label": "%d/%d" % (w.month, w.day),
            "start": w.strftime("%Y-%m-%d"),
            "calories": round(acc[w]["cal"]),
            "spend": round(acc[w]["spend"], 2),
            "orders": acc[w]["n"],
        }
        for w in keys
    ]


def _categories(orders):
    spend, cal, cnt = defaultdict(float), defaultdict(float), defaultdict(int)
    for o in orders:
        for it in o["items"]:
            c = it["category"]
            spend[c] += it["price"] * it["qty"]
            cal[c] += it["calories"]
            cnt[c] += it["qty"]
    rows = [
        {"name": k, "spend": round(v, 2), "calories": round(cal[k]), "count": cnt[k]}
        for k, v in spend.items()
    ]
    order_index = {n: i for i, n in enumerate(C.CATEGORY_ORDER)}
    rows.sort(key=lambda r: (order_index.get(r["name"], 99), -r["spend"]))
    return rows


def _top_items(orders, limit):
    cnt, spend = Counter(), defaultdict(float)
    for o in orders:
        for it in o["items"]:
            cnt[it["name"]] += it["qty"]
            spend[it["name"]] += it["price"] * it["qty"]
    return [
        {"name": n, "count": c, "spend": round(spend[n], 2)}
        for n, c in cnt.most_common(limit)
    ]


def _time_of_day(orders):
    c = Counter(time_bucket(o["hour"]) for o in orders)
    return [{"label": lab, "count": c.get(lab, 0)} for lab, _, _ in C.TIME_BUCKETS]


def _weekdays(orders):
    c = Counter(o["dt"].weekday() for o in orders)
    return [{"label": nm, "count": c.get(i, 0)} for i, nm in enumerate(C.WEEKDAY_NAMES)]


def derive_persona(orders):
    """消费人格：只依赖已算好的计数与阈值，规则集中在 config。"""
    n = len(orders)
    if n == 0:
        return {"tags": [], "main": "麦门常客", "desc": "稳定的幸福，是一份熟悉的味道。",
                "keywords": []}
    late = sum(1 for o in orders if o["hour"] >= C.LATE_NIGHT_FROM or o["hour"] <= C.LATE_NIGHT_TO)
    breakfast = sum(1 for o in orders if C.BREAKFAST_FROM <= o["hour"] <= C.BREAKFAST_TO)
    avg = sum(o["total"] for o in orders) / n
    cats = _categories(orders)
    top_cat = cats[0]["name"] if cats else "主餐"
    wd = Counter(o["dt"].weekday() for o in orders)
    top_wd = max(wd.items(), key=lambda x: x[1])

    tags = []
    if late / n > C.PERSONA_LATE_NIGHT_RATE:
        tags.append({"name": "深夜碳水战士", "why": "夜深了，麦麦才是你的加油站。"})
    elif breakfast / n > C.PERSONA_BREAKFAST_RATE:
        tags.append({"name": "早起元气派", "why": "一天的好状态从麦满分开始。"})
    if top_wd[0] == 2 and top_wd[1] >= C.PERSONA_WEEKDAY_MIN:
        tags.append({"name": "周三快乐汉堡人", "why": "周三的快乐，是巨无霸给的。"})
    if avg > C.PERSONA_BIG_SPENDER:
        tags.append({"name": "麦门土豪", "why": "套餐加购从不手软。"})
    if not tags:
        tags.append({"name": "麦门常客", "why": "稳定的幸福，是一份熟悉的味道。"})
    if top_cat == "甜品":
        tags.append({"name": "甜度超标", "why": "正餐可以省，甜品不能少。"})

    return {
        "tags": tags,
        "main": tags[0]["name"],
        "desc": "；".join(t["why"] for t in tags),
        "keywords": [t["name"] for t in tags] + [top_cat],
    }


def _heatmap(orders):
    """时段 × 星期的订单密度矩阵（**行=时段，列=星期**，读法同 GitHub 贡献图）。

    折线图看趋势、柱状图看分布，但「周三深夜是不是你的固定节目」只有热力图说得清。
    这样排布是宽扁的：7 列星期 × 5 行时段，比反过来更省垂直空间（手机竖屏友好）。
    """
    rows = [lab for lab, _, _ in C.TIME_BUCKETS]
    cols = list(C.WEEKDAY_NAMES)
    ri = {lab: i for i, lab in enumerate(rows)}
    grid = [[0] * len(cols) for _ in rows]
    for o in orders:
        i = ri.get(time_bucket(o["hour"]))
        if i is not None:
            grid[i][o["dt"].weekday()] += 1
    flat = [v for row in grid for v in row]
    peak = {"count": 0, "weekday": "—", "time": "—"}
    for i, row in enumerate(grid):
        for j, v in enumerate(row):
            if v > peak["count"]:
                peak = {"count": v, "weekday": cols[j], "time": rows[i]}
    return {
        "rows": rows,
        "cols": cols,
        "grid": grid,
        "max": max(flat) if flat else 0,
        "total": sum(flat),
        "peak": peak,
    }


def _longest_streak(orders):
    """最长连续打卡：连续自然日都下了单的最长段。"""
    days = sorted({o["dt"].date() for o in orders})
    if not days:
        return {"days": 0, "start": "", "end": ""}
    best = cur = 1
    bs = be = cs = ce = days[0]
    for d in days[1:]:
        if (d - ce).days == 1:
            ce = d
            cur += 1
        else:
            cs = ce = d
            cur = 1
        if cur > best:
            best, bs, be = cur, cs, ce
    return {"days": best, "start": bs.strftime("%Y-%m-%d"),
            "end": be.strftime("%Y-%m-%d")}


def _order_snapshot(o):
    """一笔订单的「可讲述」快照：能被记住的那一天，而不是抽象的总数。"""
    main = o["items"][0]["name"] if o["items"] else "——"
    return {
        "date": o["dt"].strftime("%Y-%m-%d"),
        "time": o["dt"].strftime("%H:%M"),
        "weekday": C.WEEKDAY_NAMES[o["dt"].weekday()],
        "store": o["store"] or "——",
        "item": main,
        "items": [it["name"] for it in o["items"]],
        "total": round(o["total"], 2),
        "calories": round(o["calories"]),
        "hour": o["hour"],
    }


def _story(orders):
    """叙事钩子：年度报告里真正让人「啊，那天」的部分。

    只挑能被记住的**具体某一天**，不堆总数——总数在 overview 屏已经说过了。
    """
    if not orders:
        return {}
    by_time = sorted(orders, key=lambda o: o["dt"])
    first = by_time[0]
    # 「最晚一单」按时刻算（不是按日期）：23:50 比 20:00 更有画面感。
    latest = max(orders, key=lambda o: (o["hour"], o["dt"]))
    biggest = max(orders, key=lambda o: o["total"])

    cnt = Counter()
    for o in orders:
        for it in o["items"]:
            cnt[it["name"]] += it["qty"]
    lonely = [n for n, c in cnt.items() if c == 1]
    lonely.sort()

    streak = _longest_streak(orders)
    midnight = [o for o in orders if 0 <= o["hour"] <= 4]

    return {
        "first": _order_snapshot(first),
        "latest": _order_snapshot(latest),
        "biggest": _order_snapshot(biggest),
        "last": _order_snapshot(by_time[-1]),
        "streak": streak,
        "lonely_items": lonely[:C.LONELY_ITEMS_LIMIT],
        "lonely_total": len(lonely),
        "midnight_orders": len(midnight),
        "midnight_latest": (_order_snapshot(max(midnight, key=lambda o: o["dt"]))
                            if midnight else None),
    }


def _radar(orders, ov, fun, cats):
    """人格雷达：把消费习惯压成 6 个 0~100 的维度。

    每个维度除以 config.RADAR_CAPS 的刻度再封顶 100，
    这样「50% 深夜单」就是满格的深夜指数，而不是 50 分。
    """
    n = max(1, len(orders))
    by_cat = {c["name"]: c for c in cats}
    total_units = sum(c["count"] for c in cats) or 1
    distinct = len({it["name"] for o in orders for it in o["items"]})

    raws = {
        "深夜": fun["late_night_orders"] / n,
        "早起": fun["breakfast_orders"] / n,
        "外送": fun["takeout_rate"],
        "专一": (ov["top_store_orders"] / n) if ov.get("store_count") else 0.0,
        "尝鲜": distinct / total_units,
        "甜度": by_cat.get("甜品", {}).get("count", 0) / total_units,
    }
    dims = []
    for label in C.RADAR_ORDER:
        cap = C.RADAR_CAPS.get(label)
        if not cap:
            continue
        raw = raws.get(label, 0.0)
        dims.append({
            "label": label,
            "value": int(min(100, round(raw / cap * 100))),
            "raw": round(raw, 3),
        })
    return dims


def _account_view(account):
    """积分账户视图。MCP 返回的是字符串数字，统一转 int；拿不到就返回 None。"""
    if not isinstance(account, dict) or not account:
        return None
    def _i(k):
        try:
            return int(float(account.get(k) or 0))
        except (TypeError, ValueError):
            return 0
    return {
        "available": _i("availablePoint"),
        "accumulative": _i("accumulativePoint"),
        "used": _i("usedPoint"),
        "expired": _i("expiredPoint"),
        "expiring": _i("currentMouthExpirePoint"),
        "expiring_next": _i("nextMouthExpirePoint"),
        "currency": account.get("currency") or "积分",
    }


def _coupon_names(value):
    """券名列表：元素可以是字符串，也可以是带 title/name 的 dict。"""
    out = []
    for x in value or []:
        if isinstance(x, str):
            s = x.strip()
        elif isinstance(x, dict):
            s = str(x.get("title") or x.get("name") or "").strip()
        else:
            s = ""
        if s:
            out.append(s)
    return out


def _int0(value):
    """宽松转 int，失败记 0（不能用 ``_as_int``——它会把 0 顶成 1）。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _coupons_view(coupons):
    """券包视图：计数 + 券名（有名字就列出来），不臆造面额。

    ``coupons`` 有两种历史形态，都要认：
    * ``{"owned": 0, "claimable": 6}`` —— 旧结构，只存张数；
    * ``{"owned": [...], "claimable": ["板烧鸡腿堡套餐", ...]}`` —— 存券名。
    数量与名字同源：给了名单就以名单长度为准，避免「说 6 张、列 3 个」。
    """
    if isinstance(coupons, dict):
        owned_v = coupons.get("owned")
        claim_v = coupons.get("claimable")
    else:
        owned_v, claim_v = (coupons or []), None

    owned_names = _coupon_names(owned_v)
    claim_names = _coupon_names(claim_v)
    owned = (len(owned_v) if isinstance(owned_v, (list, tuple))
             else _int0(owned_v)) or len(owned_names)
    claimable = (len(claim_v) if isinstance(claim_v, (list, tuple))
                 else _int0(claim_v)) or len(claim_names)
    return {
        "owned": owned, "claimable": claimable,
        "owned_names": owned_names[:C.CAMPAIGN_LIMIT],
        "claimable_names": claim_names[:C.CAMPAIGN_LIMIT],
    }


def compute_metrics(orders, campaigns=None, now=None, account=None,
                    coupons=None, moments=None):
    """核心指标。``orders`` 由 normalize_orders 产出；空列表 → 返回 None（走空态）。"""
    campaigns = campaigns or []
    if not orders:
        return None

    n = len(orders)
    total_spend = sum(o["total"] for o in orders)
    total_cal = sum(o["calories"] for o in orders)
    dts = [o["dt"] for o in orders]
    first, last = min(dts), max(dts)
    # span_days 按「自然日」计：首尾都归零到当天 00:00 再相减。
    # 否则 10-05 12:00 → 10-12 00:00 会被算成 6 天（丢掉首日半天）。
    day0 = lambda d: d.replace(hour=0, minute=0, second=0, microsecond=0)  # noqa: E731
    end = day0(now or C.TODAY or last)
    span_days = max(1, (end - day0(first)).days + 1)

    weekly = _weekly(orders)
    categories = _categories(orders)
    top_items = _top_items(orders, C.TOP_ITEMS_LIMIT)
    tod = _time_of_day(orders)
    weekdays = _weekdays(orders)
    persona = derive_persona(orders)

    late_night = sum(1 for o in orders if o["hour"] >= C.LATE_NIGHT_FROM or o["hour"] <= C.LATE_NIGHT_TO)
    breakfast = sum(1 for o in orders if C.BREAKFAST_FROM <= o["hour"] <= C.BREAKFAST_TO)
    big = max(orders, key=lambda o: o["total"])
    max_cal_order = max(orders, key=lambda o: o["calories"])
    stores = Counter(o["store"] for o in orders if o["store"])
    top_store, top_store_n = stores.most_common(1)[0] if stores else ("—", 0)
    peak = max(tod, key=lambda x: x["count"])
    top_wd = max(weekdays, key=lambda x: x["count"])
    top_week = max(weekly, key=lambda x: x["calories"]) if weekly else None
    busiest_day = Counter(o["dt"].strftime("%Y-%m-%d") for o in orders).most_common(1)[0]

    spend_series = [w["spend"] for w in weekly]

    takeout_orders = sum(1 for o in orders if o["channel"] not in ("到店", ""))
    fun = {
        "big_mac_count": int(total_spend // C.BIG_MAC_PRICE),
        "run_hours": max(1, round(total_cal / C.RUN_KCAL_PER_HOUR)),
        "late_night_orders": late_night,
        "breakfast_orders": breakfast,
        "takeout_rate": round(takeout_orders / n, 3),
    }
    radar_ov = {"top_store_orders": top_store_n, "store_count": len(stores)}

    model = {
        "schema_version": SCHEMA_VERSION,
        "source": "unknown",   # 由 caller（cli）覆盖为 real / demo
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "period": {
            "first_date": first.strftime("%Y-%m-%d"),
            "last_date": last.strftime("%Y-%m-%d"),
            "span_days": span_days,
            "year": last.strftime("%Y"),
            "month": last.strftime("%m"),
        },
        "overview": {
            "total_orders": n,
            "total_spend": round(total_spend, 2),
            "total_calories": round(total_cal),
            "avg_spend": round(total_spend / n, 2),
            "avg_calories": round(total_cal / n),
            "freq_days": round(span_days / n, 1),
            "max_order_spend": round(big["total"], 2),
            "max_order_name": (big["items"][0]["name"] if big["items"] else "——"),
            "max_order_calories": round(max_cal_order["calories"]),
            "max_order_calories_name": (max_cal_order["items"][0]["name"]
                                        if max_cal_order["items"] else "——"),
            "top_store": top_store,
            "top_store_orders": top_store_n,
            "store_count": len(stores),
            "channels": dict(Counter(o["channel"] for o in orders if o["channel"])),
            "takeout_orders": takeout_orders,
        },
        "weekly": {
            "points": weekly,
            "budget": C.WEEKLY_CAL_BUDGET,
            "calories_series": [w["calories"] for w in weekly],
            "spend_series": spend_series,
            "labels": [w["label"] for w in weekly],
            "max_calories": max((w["calories"] for w in weekly), default=0),
            "avg_calories": round(sum(w["calories"] for w in weekly) / len(weekly)) if weekly else 0,
            "over_budget_weeks": sum(1 for w in weekly if w["calories"] > C.WEEKLY_CAL_BUDGET),
            "peak": top_week,
        },
        "categories": categories,
        "top_items": top_items,
        "time_of_day": tod,
        "weekdays": weekdays,
        "persona": persona,
        "heatmap": _heatmap(orders),
        "story": _story(orders),
        "radar": _radar(orders, radar_ov, fun, categories),
        "moments": [
            {"date": (m.get("date") or "").strip(),
             "title": (m.get("title") or "").strip(),
             "desc": (m.get("desc") or "").strip()}
            for m in (moments or []) if isinstance(m, dict)
        ][:C.CAMPAIGN_LIMIT],
        "account": _account_view(account),
        "coupons": _coupons_view(coupons),
        "campaigns": [
            {"date": (c.get("date") or "").strip(),
             "title": (c.get("title") or "").strip(),
             "desc": (c.get("desc") or "").strip()}
            for c in campaigns if isinstance(c, dict)
        ][:C.CAMPAIGN_LIMIT],
        "fun": fun,
        "peaks": {
            "time_of_day": peak,
            "weekday": top_wd,
            "busiest_day": {"date": busiest_day[0], "orders": busiest_day[1]},
        },
    }
    model["highlight"] = _highlight(model)
    return model


def _highlight(model):
    """高光时刻：挑出最有「话题度」的一条，供高光屏做主角。"""
    ov, peaks = model["overview"], model["peaks"]
    cands = [
        {"kind": "spend", "title": "最贵的一单",
         "value": "¥%.0f" % ov["max_order_spend"], "note": ov["max_order_name"]},
        {"kind": "calories", "title": "最猛的一单",
         "value": "%d kcal" % ov["max_order_calories"], "note": ov["max_order_calories_name"]},
        {"kind": "late", "title": "深夜出没",
         "value": "%d 次" % model["fun"]["late_night_orders"], "note": "21 点后 / 凌晨下单"},
        {"kind": "store", "title": "主场餐厅",
         "value": ov["top_store"], "note": "共 %d 单" % ov["top_store_orders"]},
        {"kind": "day", "title": "最忙的一天",
         "value": peaks["busiest_day"]["date"], "note": "%d 单" % peaks["busiest_day"]["orders"]},
    ]
    # 以「深夜占比」为主角判据：超过阈值就让深夜上头条。
    late_ratio = model["fun"]["late_night_orders"] / max(1, ov["total_orders"])
    if late_ratio > C.PERSONA_LATE_NIGHT_RATE:
        main = next(c for c in cands if c["kind"] == "late")
    elif model["weekly"]["peak"]:
        w = model["weekly"]["peak"]
        main = {"kind": "week", "title": "热量巅峰周",
                "value": "%d kcal" % w["calories"], "note": "从 %s 那一周开始" % w["label"]}
    else:
        main = cands[0]
    return {"main": main, "others": [c for c in cands if c is not main][:3]}


def build_model(data, now=None):
    """统一入口：orders.json dict → model dict（或 None 表示空态）。"""
    nutri = build_nutrition_map(data)
    orders = normalize_orders(data, nutri)
    return compute_metrics(
        orders, data.get("campaigns"), now=now,
        account=data.get("account"),
        coupons=data.get("coupons"),
        moments=data.get("moments"),
    )
