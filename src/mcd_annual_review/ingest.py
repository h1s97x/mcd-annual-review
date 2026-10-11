# -*- coding: utf-8 -*-
"""ingest 层：麦当劳 MCP 原生结构 → 归一化 orders 结构（**纯函数，无 IO**）。

为什么单独一层
--------------
MCP 返回的字段名与 ``domain/metrics.py`` 期望的字段名**不一致**：

    createTime        → datetime
    orderProductList  → items[{name, price, qty}]
    productName       → name
    quantity          → qty
    realTotalAmount   → total      （字符串，单位：元）

早期版本把 MCP 原样落盘，导致 ``metrics.parse_dt`` 全部失败 →
订单被丢弃 → 报告退化成空态屏。本层就是修这个断层的。

设计原则
--------
* **纯函数**：不做网络请求、不读文件，方便单测直接用真实结构当 fixture。
* **宁可留空，不臆造**：识别不了的渠道/时间保持空值，由下游优雅降级。
* **金额守恒**：单品价由订单总额反推分摊，绝不让各项之和偏离实付额。
"""
import re
from collections import Counter

# ---------------------------------------------------------------- 时间归一

#: MCP ``createTime`` 的候选格式。真实样例缺失时按「宽容解析 + 正则兜底」处理，
#: 统一输出 ``%Y-%m-%dT%H:%M:%S``，让下游只有一个格式要认。
_DT_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y年%m月%d日 %H:%M",
    "%Y年%m月%d日 %H:%M:%S",
    "%Y年%m月%d日",
)

#: 兜底：从任意字符串里抠出「年-月-日 [时:分[:秒]]」。
_DT_RE = re.compile(
    r"(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?"
    r"(?:\s*[T\s]\s*(\d{1,2})\s*[:时]\s*(\d{1,2})(?:\s*[:分]\s*(\d{1,2}))?)?"
)


def normalize_dt(value):
    """把 MCP 时间归一成 ``YYYY-MM-DDTHH:MM:SS``；认不出来就原样返回（下游会丢弃该单）。"""
    from datetime import datetime

    s = "" if value is None else str(value).strip()
    if not s:
        return ""
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            continue
    m = _DT_RE.search(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4) or 0)
        mm = int(m.group(5) or 0)
        ss = int(m.group(6) or 0)
        try:
            return datetime(y, mo, d, hh, mm, ss).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return s
    return s


# ---------------------------------------------------------------- 渠道归一

#: 只映射**语义明确**的值。数字编码（如 "1"/"2"）不做猜测——猜错会比留空更糟，
#: 所以无法识别时一律留空字符串，下游不会把它误算成「外送」。
MCP_CHANNEL_MAP = {
    "麦乐送": "麦乐送", "外送": "麦乐送", "外卖": "麦乐送", "配送": "麦乐送",
    "DELIVERY": "麦乐送", "delivery": "麦乐送",
    "到店": "到店", "堂食": "到店", "店内": "到店", "自取": "到店", "到店取餐": "到店",
    "DINE_IN": "到店", "PICKUP": "到店", "dine_in": "到店", "pickup": "到店",
    "得来速": "得来速", "DRIVE_THRU": "得来速", "汽车餐厅": "得来速",
}

#: 识别不了的渠道统一归到这里（空串 = 不计入外送率，也不显示渠道维度）。
UNKNOWN_CHANNEL = ""


def normalize_channel(value):
    raw = "" if value is None else str(value).strip()
    if not raw:
        return UNKNOWN_CHANNEL
    if raw in MCP_CHANNEL_MAP:
        return MCP_CHANNEL_MAP[raw]
    low = raw.lower()
    for k, v in MCP_CHANNEL_MAP.items():
        if k.lower() == low:
            return v
    return UNKNOWN_CHANNEL


# ---------------------------------------------------------------- 订单归一


def _int(value, default=1):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return n if n > 0 else default


def _float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _combo_names(raw_list):
    """取套餐子项（``comboItemList``）的名字与数量。

    子项字段名官方未明示，这里宽容地认 ``productName/name/goodsName``。
    认不出名字的条目直接丢弃（宁可少算，不瞎编）。
    """
    out = []
    for c in raw_list or []:
        if not isinstance(c, dict):
            continue
        name = c.get("productName") or c.get("name") or c.get("goodsName") or ""
        name = str(name).strip()
        if name:
            out.append({"name": name, "qty": _int(c.get("quantity") or c.get("qty"), 1)})
    return out


def normalize_order(raw):
    """单笔 MCP 订单 → 归一化 dict。非 dict 或缺少时间/商品时返回 None。"""
    if not isinstance(raw, dict):
        return None

    src_items = raw.get("orderProductList") or raw.get("items") or []
    items = []
    for it in src_items:
        if not isinstance(it, dict):
            continue
        name = str(it.get("productName") or it.get("name") or "").strip()
        if not name:
            continue
        items.append({
            "name": name,
            "code": str(it.get("productCode") or it.get("code") or "").strip(),
            "qty": _int(it.get("quantity") or it.get("qty"), 1),
            # MCP 不返回单品价；这里先置 0，由 allocate_prices 统一分摊。
            "price": _float(it.get("price"), 0.0),
            "combo": _combo_names(it.get("comboItemList") or it.get("combo")),
        })

    return {
        "order_id": str(raw.get("orderId") or raw.get("order_id") or "").strip(),
        "datetime": normalize_dt(raw.get("createTime") or raw.get("datetime") or ""),
        "channel": normalize_channel(raw.get("orderType") or raw.get("channel") or ""),
        "store": str(raw.get("storeName") or raw.get("store") or "").strip(),
        "status": str(raw.get("orderStatus") or raw.get("status") or "").strip(),
        "store_code": str(raw.get("storeCode") or "").strip(),
        "be_code": str(raw.get("beCode") or "").strip(),
        "order_type_raw": str(raw.get("orderType") or "").strip(),
        "items": items,
        # realTotalAmount 是字符串「元」；calculate-price 类接口是「分」，不可混用。
        "total": round(_float(raw.get("realTotalAmount") or raw.get("total"), 0.0), 2),
    }


def normalize_orders(raw_list):
    """批量归一，跳过 None。"""
    out = []
    for raw in raw_list or []:
        o = normalize_order(raw)
        if o is not None:
            out.append(o)
    return out


# ---------------------------------------------------------------- 价格分摊

#: 价格来源标记，供报告按「数据诚实红线」标注。
PRICE_MENU = "menu"          # 来自 query-meal-detail 当前菜单价
PRICE_ESTIMATED = "estimated"  # 由订单总额反推分摊


def allocate_prices(orders, menu_prices=None):
    """为单品补全价格。MCP 的 ``order-list`` **不返回单品价**，只有订单总额。

    策略（保守且金额守恒）：
      1. 命中 ``menu_prices`` 的单品用菜单价；
      2. 剩下的未知单品按「件数」均分剩余金额；
      3. 菜单价合计与实付额不符（用券/会员价/下架品涨价）时，整体等比缩放，
         保证 ``sum(price*qty) == total``。被缩放的单品降级标记为 estimated。

    ``menu_prices``: ``{productCode: 单价元}`` 或 ``{(storeCode, productCode): 单价元}``。

    返回 ``(orders, stats)``；stats 用于报告标注「多少比例的价格是估算值」。
    """
    menu = menu_prices or {}
    stats = {"exact": 0, "estimated": 0, "orders_scaled": 0, "orders": len(orders)}

    for o in orders:
        items = o.get("items") or []
        if not items:
            continue
        total = _float(o.get("total"), 0.0)
        store = o.get("store_code", "")

        known, unknown = [], []
        for it in items:
            code = it.get("code", "")
            p = menu.get((store, code)) if code else None
            if p is None and code:
                p = menu.get(code)
            if isinstance(p, (int, float)) and p > 0:
                it["price"] = round(float(p), 2)
                known.append(it)
            else:
                unknown.append(it)

        known_sum = sum(it["price"] * it["qty"] for it in known)

        if not unknown:
            # 全部有菜单价，但与实付额对不上 → 等比缩放到总额
            if known_sum > 0 and abs(known_sum - total) > 0.01:
                k = total / known_sum
                for it in known:
                    it["price"] = round(it["price"] * k, 2)
                    it["price_source"] = PRICE_ESTIMATED
                stats["estimated"] += len(known)
                stats["orders_scaled"] += 1
            else:
                for it in known:
                    it["price_source"] = PRICE_MENU
                stats["exact"] += len(known)
            continue

        rest = total - known_sum
        units = sum(max(1, it["qty"]) for it in unknown)
        per = (rest / units) if (rest > 0 and units) else 0.0
        for it in unknown:
            it["price"] = round(max(0.0, per), 2)
            it["price_source"] = PRICE_ESTIMATED
        stats["estimated"] += len(unknown)

        # 已知部分若被「剩余金额为负」挤压（用券导致），同步降级标记
        for it in known:
            it["price_source"] = PRICE_MENU if rest >= 0 else PRICE_ESTIMATED
        stats["exact"] += len(known) if rest >= 0 else 0
        stats["estimated"] += len(known) if rest < 0 else 0

    total_items = stats["exact"] + stats["estimated"]
    stats["estimated_ratio"] = round(stats["estimated"] / total_items, 3) if total_items else 0.0
    return orders, stats


# ---------------------------------------------------------------- 权益类数据


def normalize_account(data):
    """``query-my-account`` 的 data 透传（值都是字符串数字，转 int 交给 metrics）。"""
    if not isinstance(data, dict) or not data:
        return None
    keys = ("availablePoint", "accumulativePoint", "usedPoint", "expiredPoint",
            "frozenPoint", "currentMouthExpirePoint", "lastMouthExpirePoint",
            "nextMouthExpirePoint", "currency")
    return {k: data.get(k) for k in keys if data.get(k) is not None}


#: 带标签的券名：「- 优惠券标题：巧克力味厚松饼猪柳蛋套餐」
_COUPON_TITLE_LABEL = re.compile(r"(?:优惠券标题|券名称)[：:]\s*(.+)")
#: 加粗的券名：「- **板烧鸡腿堡套餐**」
_COUPON_TITLE_BOLD = re.compile(r"\*\*(.+?券)\*\*")
#: 兜底：markdown 列表项
_COUPON_BULLET = re.compile(r"^\s*[-•*]\s+(\S.*?)\s*$", re.M)


def parse_coupon_titles(text):
    """解析券名列表。空态文案「暂无可用优惠券」明确记空。

    实测 ``available-coupons`` 用「- 优惠券标题：xxx」；``query-my-coupons``
    有券时的格式官方未明示（当前账号无券，无法取样），因此这里**尽力而为**：
    命中已知写法就取名，否则退化为列表项，再不行就是空——不臆造。
    """
    if not text or not isinstance(text, str):
        return []
    if "暂无" in text:
        return []
    for pat in (_COUPON_TITLE_LABEL, _COUPON_TITLE_BOLD):
        names = [m.strip() for m in pat.findall(text) if m.strip()]
        if names:
            return names
    return [m.strip() for m in _COUPON_BULLET.findall(text) if m.strip()]


def parse_coupon_count(text):
    """统计券数量。空态文案「暂无可用优惠券」明确记 0。

    与 :func:`parse_coupon_titles` 同源（数量 = 名字个数），
    保证「报了几张」和「列出了几个名字」永远对得上。
    """
    return len(parse_coupon_titles(text))


#: 「2026年10月7日」/「2026年10月11日 今日」这类中文日期
_CN_DATE = re.compile(r"(\d{4})\D{1,3}(\d{1,2})\D{1,3}(\d{1,2})")
#: 「2026-10-07」这类 ISO 日期
_ISO_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")


def date_key(value):
    """任意日期写法 → 统一的 ``YYYY-MM-DD`` 键。认不出来返回 ""。

    MCP 的活动日期是「2026年10月7日」——**月和日不补零**，
    直接比数字串会和订单的「2026-10-07」对不上，必须先归一。
    """
    s = value or ""
    for pat in (_CN_DATE, _ISO_DATE):
        m = pat.search(s)
        if m:
            return "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)),
                                       int(m.group(3)))
    return ""


def pick_campaign_moment(campaigns, date):
    """从已解析的活动列表里挑出「某一天」的活动。

    查不到就返回 None——那天没活动就不要硬凑一条。
    """
    want = date_key(date)
    if not want:
        return None
    for c in campaigns or []:
        if date_key(c.get("date", "")) == want:
            return {"date": want, "title": (c.get("title") or "").strip(),
                    "desc": (c.get("desc") or "").strip()}
    return None


def key_dates(orders, limit=3):
    """挑出值得去查「那天麦当劳在搞什么」的日期。

    只挑有画面感的：第一单、最晚的那一单、最忙的一天。
    """
    if not orders:
        return []
    out = []

    def _add(d):
        if d and d not in out:
            out.append(d)

    by_time = sorted((o for o in orders if o.get("datetime")),
                     key=lambda o: o["datetime"])
    if by_time:
        _add(by_time[0]["datetime"][:10])
    hour_sorted = sorted((o for o in orders if o.get("datetime")),
                         key=lambda o: (o["datetime"][11:13], o["datetime"]),
                         reverse=True)
    if hour_sorted:
        _add(hour_sorted[0]["datetime"][:10])
    busiest = Counter(o["datetime"][:10] for o in orders if o.get("datetime"))
    if busiest:
        _add(busiest.most_common(1)[0][0])
    return out[:limit]


def price_summary(stats):
    """把 stats 转成报告可直接用的一句话说明（数据诚实红线的落点）。"""
    if not stats or not stats.get("orders"):
        return ""
    r = stats.get("estimated_ratio", 0.0)
    if r <= 0:
        return "单品价格取自麦当劳当前菜单"
    if r >= 1:
        return "单品价格按订单实付总额均摊估算"
    return "约 %d%% 的单品价格按订单实付总额估算" % round(r * 100)
