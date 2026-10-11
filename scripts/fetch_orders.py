#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
麦当劳 MCP 数据拉取脚本（mcd-annual-review Skill 的数据源）。

拉取 order-list / query-my-coupons / campaign-calendar / list-nutrition-foods，
归一化为 orders.json 供 generate_report.py 使用。

Token 从环境变量 MCD_MCP_TOKEN 读取（不硬编码，避免泄露）。
麦当劳 MCP 返回的是「说明文字 + 内嵌 JSON/表格」，本脚本负责把真实结构解析出来。

归一化（MCP 字段 → 报告字段）由 ``src/mcd_annual_review/ingest.py`` 完成，本脚本只管 IO。

用法:
  python fetch_orders.py probe                  # 探测四个工具的真实返回结构，落盘 raw_dump.json
  python fetch_orders.py all                    # 拉真实数据并归一化为 orders.json
  python fetch_orders.py all --menu-prices      # 额外查菜单价回填单品价（实验性，见下）
  python fetch_orders.py tools                  # 列出服务端当前提供的全部工具

关于单品价格
------------
``order-list`` **不返回单品价**，只返回订单实付总额。默认策略是按件数均摊，
并保证 ``sum(单价 × 数量) == 实付额``（金额守恒）。
``--menu-prices`` 会用订单自带的 storeCode/beCode 调 ``query-meal-detail`` 查当前菜单价
回填，命中率取决于餐品是否仍在售，未命中的部分仍走均摊。
"""
import json
import os
import re
import sys
from datetime import datetime
import urllib.request
import urllib.error

_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(os.path.dirname(_HERE), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from mcd_annual_review import ingest  # noqa: E402

MCP_URL = "https://mcp.mcd.cn"
TOOLS = ["order-list", "query-my-coupons", "campaign-calendar", "list-nutrition-foods",
         "query-my-account", "available-coupons"]

#: 「那天在搞什么活动」最多查几天（每次一个 specifiedDate 请求）。
MOMENT_DATE_LIMIT = 3

#: 菜单价采集上限：每单最多补 6 个单品，避免触发 600 次/分钟限流。
MENU_PRICE_LIMIT_PER_ORDER = 6
MENU_PRICE_MAX_CALLS = 120


def get_token():
    t = os.environ.get("MCD_MCP_TOKEN", "")
    if not t:
        sys.exit("缺少环境变量 MCD_MCP_TOKEN，请先 export MCD_MCP_TOKEN=你的Token")
    return t


def _post(payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(MCP_URL, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    req.add_header("Authorization", "Bearer " + get_token())
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return {"_http_error": e.code, "_body": e.read().decode("utf-8", "replace")}
    except Exception as e:  # noqa: BLE001
        return {"_error": str(e)}
    return _parse(raw)


def _parse(raw):
    raw = raw.strip()
    if raw.startswith("{"):
        try:
            return json.loads(raw)
        except Exception:  # noqa: BLE001
            pass
    out = None
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            chunk = line[5:].strip()
            if chunk:
                try:
                    out = json.loads(chunk)
                except Exception:  # noqa: BLE001
                    pass
    return out or {"_raw": raw[:500]}


def initialize():
    _post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
           "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                      "clientInfo": {"name": "mcd-annual-review", "version": "1.0.0"}}})
    _post({"jsonrpc": "2.0", "method": "notifications/initialized"})


def call_tool(name, arguments=None):
    initialize()
    r = _post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
               "params": {"name": name, "arguments": arguments or {}}})
    return extract_text(r)


def extract_text(resp):
    if not isinstance(resp, dict):
        return resp
    if "_http_error" in resp or "_error" in resp:
        return resp
    result = resp.get("result") or {}
    content = result.get("content") or []
    texts = []
    for c in content:
        if isinstance(c, dict) and c.get("type") == "text":
            texts.append(c.get("text", ""))
    joined = "\n".join(texts)
    return joined


def _find_original_json(text):
    """从 '## Original Response' 之后提取内嵌 JSON 并解析。"""
    idx = text.find("## Original Response")
    if idx == -1:
        m = re.search(r"\{.*\}", text, re.S)
        return json.loads(m.group(0)) if m else {}
    sub = text[idx:]
    s = sub.find("{")
    e = sub.rfind("}")
    if s == -1 or e == -1:
        return {}
    try:
        return json.loads(sub[s:e + 1])
    except Exception:  # noqa: BLE001
        return {}


def _parse_nutrition(text):
    """解析 list-nutrition-foods：data 字段是 '[160]{cols}:\\n rows' 文本表。"""
    obj = _find_original_json(text)
    data = obj.get("data") if isinstance(obj, dict) else None
    if not isinstance(data, str):
        return []
    m = re.search(r"\]\{([^}]*)\}", data)
    cols = [c.strip() for c in m.group(1).split(",")] if m else []
    out = []
    for line in data.split("\n"):
        line = line.strip()
        if not line or line.startswith("["):
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < len(cols):
            continue
        rec = dict(zip(cols, parts))
        out.append(rec)
    return out


def _parse_campaigns(text):
    """解析 campaign-calendar 的 markdown 活动列表。"""
    out = []
    blocks = re.split(r"####\s*", text)
    for b in blocks[1:]:
        dm = re.match(r"(.*?)(?:\n|$)", b)
        date = dm.group(1).strip() if dm else ""
        titles = re.findall(r"\*\*活动标题\*\*[：:]\s*(.+?)(?=\n)", b)
        descs = re.findall(r"\*\*活动内容介绍\*\*[：:]\s*(.+?)(?=\n\s*\n|\n\s*\*\*|$)", b, re.S)
        for i, t in enumerate(titles):
            out.append({"date": date, "title": t.strip(),
                        "desc": (descs[i].strip() if i < len(descs) else "")})
    return out


# ------------------------------------------------------------- 菜单价（实验性）

def _pick_price(obj):
    """从 query-meal-detail 返回体里取单价（元）。

    金额单位在 MCP 里并不统一（order-list 是元，calculate-price 是分）。
    这里用「>=100 视为分」的启发式换算；**且**最终仍会被 allocate_prices 按实付额
    等比缩放，所以即使猜错也不会让总额失真。
    """
    cands = []
    for key in ("price", "productPrice", "salePrice", "sellPrice", "originalPrice"):
        v = obj.get(key)
        if isinstance(v, (int, float)) and v > 0:
            cands.append(float(v))
        elif isinstance(v, str):
            try:
                f = float(v)
            except ValueError:
                continue
            if f > 0:
                cands.append(f)
    if not cands:
        return None
    v = min(cands)
    return round(v / 100.0, 2) if v >= 100 else round(v, 2)


def _walk_price(node, depth=0):
    """在嵌套结构里找第一个可信的价格字段。"""
    if depth > 4 or not isinstance(node, dict):
        return None
    p = _pick_price(node)
    if p is not None:
        return p
    for v in node.values():
        if isinstance(v, dict):
            p = _walk_price(v, depth + 1)
            if p is not None:
                return p
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, dict):
                    p = _walk_price(x, depth + 1)
                    if p is not None:
                        return p
    return None


def collect_menu_prices(orders, verbose=True):
    """用订单自带的 storeCode/beCode 查当前菜单价，返回 {code: 元}。

    失败静默：查不到就返回已有结果，由 allocate_prices 走均摊兜底。
    """
    menu, calls, cache = {}, 0, set()
    for o in orders:
        if calls >= MENU_PRICE_MAX_CALLS:
            break
        store, be = o.get("store_code", ""), o.get("be_code", "")
        if not store or not be:
            continue
        for it in o.get("items", [])[:MENU_PRICE_LIMIT_PER_ORDER]:
            code = it.get("code", "")
            key = (store, code)
            if not code or key in cache:
                continue
            cache.add(key)
            if calls >= MENU_PRICE_MAX_CALLS:
                break
            calls += 1
            try:
                txt = call_tool("query-meal-detail",
                                {"code": code, "storeCode": store, "beCode": be})
                obj = _find_original_json(txt) if isinstance(txt, str) else {}
                p = _walk_price(obj)
            except Exception:  # noqa: BLE001
                p = None
            if p:
                menu[key] = p
    if verbose:
        print("     菜单价：调用 %d 次，命中 %d 个单品" % (calls, len(menu)))
    return menu


# ------------------------------------------------------------- 权益与活动时刻

def collect_moments(orders, verbose=True):
    """查「那天下单时，麦当劳正在搞什么活动」。

    ``campaign-calendar`` 支持 ``specifiedDate``（yyyy-MM-dd），
    这里只对少数有画面感的日期发请求，避免打满限流。
    查不到就返回已有结果——不硬凑活动。
    """
    all_campaigns = _parse_campaigns(_read_dump("campaign-calendar"))
    moments = []
    for d in ingest.key_dates(orders, MOMENT_DATE_LIMIT):
        try:
            txt = call_tool("campaign-calendar", {"specifiedDate": d})
            day = _parse_campaigns(txt) if isinstance(txt, str) else []
        except Exception:  # noqa: BLE001
            day = []
        hit = ingest.pick_campaign_moment(day or all_campaigns, d)
        if hit and hit.get("title"):
            moments.append(hit)
    if verbose:
        print("     活动时刻：命中 %d / %d 个日期" % (
            len(moments), min(len(ingest.key_dates(orders, MOMENT_DATE_LIMIT)),
                              MOMENT_DATE_LIMIT)))
    return moments


def _read_dump(tool):
    try:
        with open("raw_dump.json", encoding="utf-8") as f:
            return json.load(f).get(tool, "") or ""
    except (OSError, ValueError):
        return ""


# ------------------------------------------------------------- 主流程

def probe():
    dump = {}
    for t in TOOLS:
        print(">> calling", t)
        dump[t] = call_tool(t)
        v = dump[t]
        if isinstance(v, str):
            print("   text len:", len(v), "| head:", v[:60].replace("\n", " "))
    with open("raw_dump.json", "w", encoding="utf-8") as f:
        json.dump(dump, f, ensure_ascii=False, indent=2)
    print("saved raw_dump.json")


def list_tools():
    initialize()
    r = _post({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
    names = [t.get("name") for t in (r.get("result") or {}).get("tools", []) or []]
    print("服务端提供 %d 个工具：" % len(names))
    for n in names:
        print("  -", n)


def transform(with_menu_prices=False):
    with open("raw_dump.json", encoding="utf-8") as f:
        dump = json.load(f)
    ol = dump.get("order-list", "") or ""
    nut_text = dump.get("list-nutrition-foods", "") or ""
    camp_text = dump.get("campaign-calendar", "") or ""
    coup_text = dump.get("query-my-coupons", "") or ""
    acct_text = dump.get("query-my-account", "") or ""
    avail_text = dump.get("available-coupons", "") or ""

    ol_json = _find_original_json(ol) if isinstance(ol, str) else {}
    raw_orders = []
    if isinstance(ol_json, dict):
        # MCP 可能返回 data:{}（新账号无订单），用 or {} 兜住
        raw_orders = ((ol_json.get("data") or {}).get("list") or [])

    # ★ 关键一步：MCP 原生字段 → 报告期望的归一化结构
    orders = ingest.normalize_orders(raw_orders)

    menu = collect_menu_prices(orders) if (with_menu_prices and orders) else {}
    orders, price_stats = ingest.allocate_prices(orders, menu)

    nutrition = _parse_nutrition(nut_text) if isinstance(nut_text, str) else []
    campaigns = _parse_campaigns(camp_text) if isinstance(camp_text, str) else []
    # 券：存**券名**而不是张数——尾声页要把券名列出来（只有名字才列得出来）。
    mine_coupons = ingest.parse_coupon_titles(coup_text) if isinstance(coup_text, str) else []
    claim_coupons = (ingest.parse_coupon_titles(avail_text)
                     if isinstance(avail_text, str) else [])

    acct_json = _find_original_json(acct_text) if isinstance(acct_text, str) else {}
    account = ingest.normalize_account(
        (acct_json.get("data") if isinstance(acct_json, dict) else None))
    moments = collect_moments(orders) if orders else []

    out = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": "mcd-mcp",
        "demo": False,
        "orders": orders,
        "nutrition": nutrition,
        "campaigns": campaigns,
        "coupons": {"owned": mine_coupons, "claimable": claim_coupons},
        "account": account,
        "moments": moments,
        "price_stats": price_stats,
    }
    with open("orders.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("saved orders.json | orders=%d nutrition=%d campaigns=%d coupons=%d(持有) "
          "%d(可领)"
          % (len(orders), len(nutrition), len(campaigns),
             len(mine_coupons), len(claim_coupons)))
    if orders:
        print("     价格来源：%s" % (ingest.price_summary(price_stats) or "—"))
    else:
        print("     提示：该账号暂无历史订单，报告将显示空态引导屏。")


def main():
    args = sys.argv[1:]
    mode = args[0] if args else "probe"
    if mode == "probe":
        probe()
    elif mode == "tools":
        list_tools()
    elif mode == "all":
        probe()
        transform(with_menu_prices="--menu-prices" in args)
    else:
        print("usage: fetch_orders.py [probe|tools|all] [--menu-prices]")


if __name__ == "__main__":
    main()
