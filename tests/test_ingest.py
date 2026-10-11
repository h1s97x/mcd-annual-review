#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ingest 层测试：**用麦当劳 MCP 的真实字段结构**验证归一化与端到端链路。

这是 P0 的核心回归防线。早期版本的 bug 是：``fetch_orders.py`` 把 MCP 原生对象
原样落盘，而 ``metrics.py`` 只认归一化字段 → 全部订单被丢弃 → 报告变空态屏。
本文件直接把 MCP 原生结构喂进 ``build_model``，一旦再出现字段断层就会红。

运行:
  python -m unittest tests.test_ingest -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from mcd_annual_review import ingest  # noqa: E402
from mcd_annual_review.domain import metrics as M  # noqa: E402
from mcd_annual_review.cli import detect_source  # noqa: E402


# ------------------------------------------------------------------ fixtures

#: 与 2026-10-11 实测 order-list 的字段说明完全一致（data.list[] 的真实结构）。
MCP_ORDERS = [
    {
        "orderId": "1030938730000733964700499858",
        "orderType": "2",
        "createTime": "2026-03-12 12:34:56",
        "beType": "1",
        "beCode": "88001",
        "storeCode": "S001",
        "storeName": "科技园店",
        "orderStatus": "已完成",
        "orderProductList": [
            {
                "productCode": "10001",
                "productName": "超值午餐套餐",     # 套餐名：营养表与分类规则都匹配不到
                "quantity": 1,
                "comboItemList": [
                    {"productName": "中薯条", "quantity": 1},
                    {"productName": "可乐中杯", "quantity": 1},
                ],
            },
            {"productCode": "10002", "productName": "麦旋风", "quantity": 2},
        ],
        "realTotalAmount": "58.00",
    },
    {
        "orderId": "1030938730000733964700499859",
        "orderType": "1",
        "createTime": "2026-03-20 08:10:00",
        "beType": "1",
        "beCode": "88002",
        "storeCode": "S002",
        "storeName": "滨江路店",
        "orderStatus": "已完成",
        "orderProductList": [
            {"productCode": "20001", "productName": "猪柳麦满分", "quantity": 1},
            {"productCode": "20002", "productName": "豆浆", "quantity": 1},
        ],
        "realTotalAmount": "22.50",
    },
]

NUTRITION = [
    {"productName": "中薯条", "energyKcal": "337"},
    {"productName": "可乐中杯", "energyKcal": "150"},
    {"productName": "麦旋风", "energyKcal": "200"},
    {"productName": "猪柳麦满分", "energyKcal": "308"},
    {"productName": "豆浆", "energyKcal": "120"},
]


def mcp_payload(orders=None):
    return {
        "generated_at": "2026-10-11T00:38:03",
        "source": "mcd-mcp",
        "demo": False,
        "orders": orders if orders is not None else MCP_ORDERS,
        "nutrition": NUTRITION,
        "campaigns": [],
        "coupons": [],
    }


# ------------------------------------------------------------------ 时间归一

class TestNormalizeDt(unittest.TestCase):
    def test_iso_and_space_formats(self):
        self.assertEqual(ingest.normalize_dt("2026-03-12 12:34:56"), "2026-03-12T12:34:56")
        self.assertEqual(ingest.normalize_dt("2026-03-12T12:34:56"), "2026-03-12T12:34:56")
        self.assertEqual(ingest.normalize_dt("2026/03/12 12:34"), "2026-03-12T12:34:00")

    def test_date_only_becomes_midnight(self):
        self.assertEqual(ingest.normalize_dt("2026-03-12"), "2026-03-12T00:00:00")

    def test_chinese_format(self):
        self.assertEqual(ingest.normalize_dt("2026年3月12日 12:34"), "2026-03-12T12:34:00")

    def test_unparsable_is_passed_through(self):
        """认不出来就原样返回，下游 parse_dt 也会失败并丢弃该单——不会静默造时间。"""
        self.assertEqual(ingest.normalize_dt("上周三中午"), "上周三中午")
        self.assertEqual(ingest.normalize_dt(""), "")
        self.assertEqual(ingest.normalize_dt(None), "")


# ------------------------------------------------------------------ 渠道归一

class TestNormalizeChannel(unittest.TestCase):
    def test_known_values(self):
        self.assertEqual(ingest.normalize_channel("麦乐送"), "麦乐送")
        self.assertEqual(ingest.normalize_channel("DELIVERY"), "麦乐送")
        self.assertEqual(ingest.normalize_channel("堂食"), "到店")
        self.assertEqual(ingest.normalize_channel("PICKUP"), "到店")

    def test_unknown_code_stays_empty(self):
        """数字编码不猜测：留空，避免被 metrics 误算成外卖而污染外送率。"""
        self.assertEqual(ingest.normalize_channel("1"), "")
        self.assertEqual(ingest.normalize_channel("2"), "")
        self.assertEqual(ingest.normalize_channel(""), "")


# ------------------------------------------------------------------ 订单归一

class TestNormalizeOrder(unittest.TestCase):
    def test_field_mapping(self):
        o = ingest.normalize_order(MCP_ORDERS[0])
        self.assertEqual(o["order_id"], "1030938730000733964700499858")
        self.assertEqual(o["datetime"], "2026-03-12T12:34:56")
        self.assertEqual(o["store"], "科技园店")
        self.assertEqual(o["status"], "已完成")
        self.assertEqual(o["store_code"], "S001")
        self.assertEqual(o["be_code"], "88001")
        self.assertEqual(o["total"], 58.0)          # 字符串 "58.00" → float
        self.assertEqual(o["channel"], "")          # orderType="2" 不猜测

    def test_items_and_combo(self):
        o = ingest.normalize_order(MCP_ORDERS[0])
        self.assertEqual(len(o["items"]), 2)
        first = o["items"][0]
        self.assertEqual(first["name"], "超值午餐套餐")
        self.assertEqual(first["code"], "10001")
        self.assertEqual(first["qty"], 1)
        self.assertEqual(first["price"], 0.0)       # MCP 不给单品价，待分摊
        self.assertEqual([c["name"] for c in first["combo"]], ["中薯条", "可乐中杯"])

    def test_non_dict_is_dropped(self):
        self.assertIsNone(ingest.normalize_order(None))
        self.assertIsNone(ingest.normalize_order("oops"))

    def test_empty_account_no_crash(self):
        """实测：新账号 order-list 返回 data:{} → 必须优雅变空列表，不能炸。"""
        self.assertEqual(ingest.normalize_orders([]), [])
        self.assertEqual(ingest.normalize_orders(None), [])


# ------------------------------------------------------------------ 价格分摊

class TestAllocatePrices(unittest.TestCase):
    def _orders(self):
        return ingest.normalize_orders(MCP_ORDERS)

    def test_sum_equals_paid_total(self):
        """金额守恒：单品价 × 数量 之和 == 实付额（允许 1 分四舍五入误差）。"""
        orders, _ = ingest.allocate_prices(self._orders())
        for o in orders:
            s = sum(i["price"] * i["qty"] for i in o["items"])
            self.assertAlmostEqual(s, o["total"], delta=0.05)

    def test_even_split_by_quantity(self):
        orders, _ = ingest.allocate_prices(self._orders())
        # 第 2 单：2 个单品各 1 件，22.50 均分
        second = orders[1]
        self.assertAlmostEqual(second["items"][0]["price"], 11.25, delta=0.01)
        self.assertAlmostEqual(second["items"][1]["price"], 11.25, delta=0.01)

    def test_menu_price_is_used_and_scaled_to_total(self):
        """命中菜单价的用菜单价；与实付额不符时等比缩放，总额仍然守恒。"""
        orders, stats = ingest.allocate_prices(
            self._orders(), {"20001": 18.0, "20002": 6.0})
        second = orders[1]
        total = sum(i["price"] * i["qty"] for i in second["items"])
        self.assertAlmostEqual(total, 22.50, delta=0.02)
        # 菜单价 18 : 6 = 3 : 1，缩放后仍保持这个比例
        ratio = second["items"][0]["price"] / second["items"][1]["price"]
        self.assertAlmostEqual(ratio, 3.0, delta=0.05)
        self.assertGreater(stats["orders_scaled"], 0)

    def test_stats_ratio_reported(self):
        _, stats = ingest.allocate_prices(self._orders())
        self.assertEqual(stats["estimated_ratio"], 1.0)   # 全靠估算
        self.assertTrue(ingest.price_summary(stats))

    def test_empty_orders_safe(self):
        orders, stats = ingest.allocate_prices([])
        self.assertEqual(orders, [])
        self.assertEqual(stats["estimated_ratio"], 0.0)


# ------------------------------------------------------------------ 端到端

class TestEndToEnd(unittest.TestCase):
    """把 MCP 原生结构直接喂给 build_model，验算最终数字。"""

    def model(self):
        data = mcp_payload()
        data["orders"] = ingest.normalize_orders(MCP_ORDERS)
        _, _ = ingest.allocate_prices(data["orders"])
        return M.build_model(data)

    def test_orders_are_not_dropped(self):
        """P0 回归：MCP 原生字段若被原样落盘，这里会退化成 None（空态屏）。"""
        m = self.model()
        self.assertIsNotNone(m)
        self.assertEqual(m["overview"]["total_orders"], 2)

    def test_raw_mcp_structure_also_works(self):
        """不经过 ingest、直接把 MCP 返回丢进 build_model 也能算对（双保险）。"""
        m = M.build_model(mcp_payload())
        self.assertIsNotNone(m)
        self.assertEqual(m["overview"]["total_orders"], 2)
        self.assertAlmostEqual(m["overview"]["total_spend"], 80.5, delta=0.01)

    def test_totals(self):
        m = self.model()
        self.assertAlmostEqual(m["overview"]["total_spend"], 80.5, delta=0.01)
        # 套餐热量靠 comboItemList 兜底：(337+150) + 200*2 + 308 + 120
        self.assertEqual(m["overview"]["total_calories"], 487 + 400 + 308 + 120)

    def test_raw_mcp_prices_are_not_all_zero(self):
        """MCP 不给单品价，但品类占比不能因此全变 0（metrics 内兜底按件数分摊）。"""
        m = M.build_model(mcp_payload())
        spend = sum(c["spend"] for c in m["categories"])
        self.assertGreater(spend, 0)
        self.assertAlmostEqual(spend, m["overview"]["total_spend"], delta=0.5)

    def test_combo_fallback_for_category(self):
        """「超值午餐套餐」本身归不了类，靠子项「中薯条」归到小吃。"""
        m = self.model()
        cats = {c["name"]: c["count"] for c in m["categories"]}
        self.assertIn("小吃", cats)
        self.assertEqual(cats["小吃"], 1)

    def test_combo_fallback_for_calories(self):
        """没有 combo 兜底时套餐热量会被记成 0——这里确保它没被吞掉。"""
        m = self.model()
        self.assertGreater(m["overview"]["total_calories"], 0)

    def test_period_and_store(self):
        m = self.model()
        self.assertEqual(m["period"]["first_date"], "2026-03-12")
        self.assertEqual(m["period"]["last_date"], "2026-03-20")
        self.assertEqual(m["overview"]["store_count"], 2)

    def test_empty_account_yields_empty_state(self):
        self.assertIsNone(M.build_model(mcp_payload(orders=[])))

    def test_real_source_is_detected(self):
        data = mcp_payload()
        self.assertEqual(detect_source(data, "orders.json"), "real")
        self.assertEqual(detect_source(data, "sample_orders.json"), "demo")


# ------------------------------------------------------------------ 权益类

class TestRewards(unittest.TestCase):
    def test_normalize_account(self):
        a = ingest.normalize_account({
            "availablePoint": "120", "accumulativePoint": "900",
            "usedPoint": "780", "currentMouthExpirePoint": "30",
            "currency": "麦享会积分"})
        self.assertEqual(a["availablePoint"], "120")
        self.assertEqual(a["currency"], "麦享会积分")

    def test_normalize_account_empty(self):
        self.assertIsNone(ingest.normalize_account({}))
        self.assertIsNone(ingest.normalize_account(None))

    def test_account_view_in_model(self):
        m = M.build_model({
            "orders": MCP_ORDERS, "nutrition": NUTRITION,
            "account": {"availablePoint": "120", "accumulativePoint": "900",
                        "currency": "麦享会积分"},
        })
        self.assertEqual(m["account"]["available"], 120)
        self.assertEqual(m["account"]["accumulative"], 900)

    def test_coupon_count_empty_wording(self):
        self.assertEqual(ingest.parse_coupon_count("暂无可用优惠券"), 0)
        self.assertEqual(ingest.parse_coupon_count(""), 0)

    def test_coupon_count_known_format(self):
        """实测 available-coupons 的格式：「- 优惠券标题：xxx」。"""
        txt = ("### 麦麦省优惠券列表：\n"
               "- 优惠券标题：巧克力味厚松饼猪柳蛋套餐 \n"
               "- 优惠券标题：板烧鸡腿堡套餐 \n")
        self.assertEqual(ingest.parse_coupon_count(txt), 2)

    def test_coupon_titles_parsed(self):
        """券名要能取出来——尾声页靠它把券逐条列出来，而不是只说「还有 N 张」。"""
        txt = ("### 麦麦省优惠券列表：\n"
               "- 优惠券标题：巧克力味厚松饼猪柳蛋套餐 \n"
               "- 优惠券标题：板烧鸡腿堡套餐 \n")
        self.assertEqual(ingest.parse_coupon_titles(txt),
                         ["巧克力味厚松饼猪柳蛋套餐", "板烧鸡腿堡套餐"])
        self.assertEqual(ingest.parse_coupon_titles("暂无可用优惠券"), [])
        self.assertEqual(ingest.parse_coupon_titles(""), [])
        # 数量与名字同源：报了几张就该列出几个，不会「说 3 张、列 2 个」
        self.assertEqual(ingest.parse_coupon_count(txt),
                         len(ingest.parse_coupon_titles(txt)))

    def test_coupon_view_lists_names(self):
        """metrics 的券包视图：给了券名就按名字计数。"""
        m = M.build_model({
            "orders": MCP_ORDERS, "nutrition": NUTRITION,
            "coupons": {"owned": [], "claimable": ["A 券", "B 券", "C 券"]},
        })
        self.assertEqual(m["coupons"]["claimable"], 3)
        self.assertEqual(m["coupons"]["claimable_names"], ["A 券", "B 券", "C 券"])

    def test_pick_campaign_moment(self):
        camps = [{"date": "2026年03月12日", "title": "超值午餐", "desc": ""}]
        hit = ingest.pick_campaign_moment(camps, "2026-03-12")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["title"], "超值午餐")

    def test_pick_campaign_moment_miss(self):
        """查不到就返回 None，不硬凑一条活动。"""
        camps = [{"date": "2026年05月01日", "title": "五一", "desc": ""}]
        self.assertIsNone(ingest.pick_campaign_moment(camps, "2026-03-12"))

    def test_key_dates(self):
        orders = ingest.normalize_orders(MCP_ORDERS)
        ds = ingest.key_dates(orders, 3)
        self.assertIn("2026-03-12", ds)      # 最早一单
        self.assertLessEqual(len(ds), 3)


# ------------------------------------------------------------------ 故事 / 雷达 / 热力图

class TestStory(unittest.TestCase):
    def model(self):
        return M.build_model(mcp_payload())

    def test_first_and_latest(self):
        st = self.model()["story"]
        self.assertEqual(st["first"]["date"], "2026-03-12")
        self.assertEqual(st["first"]["item"], "超值午餐套餐")
        # 最晚一单按时刻算：12:34 的那一单 vs 08:10 → 选 12:34
        self.assertEqual(st["latest"]["time"], "12:34")

    def test_streak_counts_consecutive_days(self):
        st = self.model()["story"]
        # 两单相隔 8 天，没有连续 → 最长 1 天
        self.assertEqual(st["streak"]["days"], 1)
        self.assertEqual(st["streak"]["start"], "2026-03-12")

    def test_streak_detects_real_run(self):
        payload = mcp_payload()
        days = ["2026-04-01", "2026-04-02", "2026-04-03", "2026-04-10"]
        payload["orders"] = [
            {"orderId": "A%d" % i, "createTime": d + " 12:00:00",
             "orderProductList": [{"productName": "巨无霸", "quantity": 1}],
             "realTotalAmount": "25.00"}
            for i, d in enumerate(days)]
        st = M.build_model(payload)["story"]
        self.assertEqual(st["streak"]["days"], 3)
        self.assertEqual(st["streak"]["start"], "2026-04-01")
        self.assertEqual(st["streak"]["end"], "2026-04-03")

    def test_lonely_items(self):
        """只点过一次的单品——「孤品」彩蛋的判据。"""
        payload = mcp_payload()
        payload["orders"] = [
            {"orderId": "X1", "createTime": "2026-05-01 12:00:00",
             "orderProductList": [{"productName": "巨无霸", "quantity": 2},
                                  {"productName": "麦旋风", "quantity": 1}],
             "realTotalAmount": "60.00"},
            {"orderId": "X2", "createTime": "2026-05-02 12:00:00",
             "orderProductList": [{"productName": "巨无霸", "quantity": 1}],
             "realTotalAmount": "25.00"},
        ]
        st = M.build_model(payload)["story"]
        self.assertIn("麦旋风", st["lonely_items"])   # 只点过 1 份
        self.assertNotIn("巨无霸", st["lonely_items"])  # 点过 3 份

    def test_midnight_orders(self):
        payload = mcp_payload()
        payload["orders"] = [
            {"orderId": "N1", "createTime": "2026-05-01 02:30:00",
             "orderProductList": [{"productName": "巨无霸", "quantity": 1}],
             "realTotalAmount": "25.00"}]
        self.assertEqual(M.build_model(payload)["story"]["midnight_orders"], 1)


class TestHeatmapAndRadar(unittest.TestCase):
    def model(self):
        return M.build_model(mcp_payload())

    def test_heatmap_shape_and_total(self):
        hm = self.model()["heatmap"]
        self.assertEqual(len(hm["grid"]), len(hm["rows"]))       # 行 = 时段
        self.assertEqual(len(hm["grid"][0]), len(hm["cols"]))    # 列 = 星期
        self.assertEqual(len(hm["cols"]), 7)
        self.assertEqual(hm["total"], 2)                          # 两单都要落格

    def test_heatmap_peak(self):
        hm = self.model()["heatmap"]
        self.assertEqual(hm["peak"]["count"], hm["max"])
        self.assertIn(hm["peak"]["weekday"], hm["cols"])

    def test_radar_dimensions(self):
        r = self.model()["radar"]
        self.assertEqual([d["label"] for d in r],
                         ["深夜", "早起", "外送", "专一", "尝鲜", "甜度"])
        for d in r:
            self.assertGreaterEqual(d["value"], 0)
            self.assertLessEqual(d["value"], 100)

    def test_radar_caps_at_100(self):
        """占比超过刻度时应封顶 100，不能溢出。"""
        payload = mcp_payload()
        payload["orders"] = [
            {"orderId": "L%d" % i, "createTime": "2026-05-0%d 23:30:00" % (i + 1),
             "orderProductList": [{"productName": "麦旋风", "quantity": 1}],
             "realTotalAmount": "10.00"}
            for i in range(4)]
        r = {d["label"]: d["value"] for d in M.build_model(payload)["radar"]}
        self.assertEqual(r["深夜"], 100)   # 100% 深夜 → 满格


class TestCharts(unittest.TestCase):
    """渲染层冒烟：SVG 能出、不带未替换的格式符。"""

    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "src"))
        from mcd_annual_review.render import charts
        self.charts = charts

    def test_radar_chart(self):
        svg = self.charts.radar_chart(
            [{"label": "深夜", "value": 80, "raw": 0.4},
             {"label": "早起", "value": 10, "raw": 0.04},
             {"label": "外送", "value": 50, "raw": 0.5},
             {"label": "专一", "value": 60, "raw": 0.42},
             {"label": "尝鲜", "value": 30, "raw": 0.15},
             {"label": "甜度", "value": 20, "raw": 0.06}])
        self.assertIn("<svg", svg)
        self.assertIn("消费人格雷达图", svg)
        self.assertNotIn("%s", svg)
        self.assertNotIn("%d", svg)

    def test_radar_chart_too_few_dims(self):
        svg = self.charts.radar_chart([{"label": "深夜", "value": 80}])
        self.assertIn("<svg", svg)
        self.assertNotIn("polygon", svg.split("aria-label")[-1])

    def test_heatmap_chart(self):
        hm = M.build_model(mcp_payload())["heatmap"]
        svg = self.charts.heatmap_chart(hm)
        self.assertIn("<svg", svg)
        self.assertIn("时段与星期热力图", svg)
        self.assertNotIn("%s", svg)
        self.assertNotIn("%d", svg)

    def test_heatmap_chart_empty(self):
        self.assertIn("<svg", self.charts.heatmap_chart({}))


if __name__ == "__main__":
    unittest.main()
