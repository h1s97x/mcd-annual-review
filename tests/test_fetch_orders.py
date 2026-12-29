#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集脚本测试：网络/协议/解析失败必须显式失败，且不得覆盖旧产物。

运行:
  python -m unittest tests.test_fetch_orders -v
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import fetch_orders as F  # noqa: E402


def envelope_text(payload):
    return ("给模型的字段说明\n## Original Response\n```json\n%s\n```\n"
            % json.dumps(payload, ensure_ascii=False))


def order_envelope(orders):
    return envelope_text({"success": True, "code": 0, "data": {"list": orders}})


def empty_order_envelope(data=None):
    payload = {"success": True, "code": 0, "data": data if data is not None else {}}
    return envelope_text(payload)


def nutrition_envelope():
    return envelope_text({
        "success": True, "code": 0,
        "data": "[2]{productName,energyKcal}:\n  巨无霸,500\n  中薯条,337\n",
    })


RAW_ORDER = {
    "orderId": "A1",
    "orderType": "到店",
    "createTime": "2026-10-05 12:30:00",
    "beCode": "88001",
    "storeCode": "S001",
    "storeName": "科技园店",
    "orderStatus": "已完成",
    "orderProductList": [
        {"productCode": "1", "productName": "巨无霸", "quantity": 1},
        {"productCode": "2", "productName": "中薯条", "quantity": 1},
    ],
    "realTotalAmount": "36.00",
}


def valid_dump():
    return {
        "order-list": order_envelope([RAW_ORDER]),
        "list-nutrition-foods": nutrition_envelope(),
        "campaign-calendar": "#### 2026年10月5日\n- **活动标题**：测试活动\n",
        "query-my-coupons": "暂无可用优惠券",
        "query-my-account": envelope_text({"success": True, "code": 0, "data": {}}),
        "available-coupons": "- 优惠券标题：测试券",
    }


class TestTransport(unittest.TestCase):
    def test_extract_text_valid_and_errors(self):
        ok = {"result": {"content": [
            {"type": "text", "text": "a"}, {"type": "image"},
            {"type": "text", "text": "b"}]}}
        self.assertEqual(F.extract_text(ok), "a\nb")
        bad = [
            {"_http_error": 401, "_body": "no"},
            {"_error": "timeout"},
            {"_raw": "oops"},
            {"error": {"code": -32602, "message": "bad params"}},
            {"jsonrpc": "2.0", "id": 2},
            {"result": {"content": [{"type": "text", "text": "boom"}], "isError": True}},
            {"result": {"content": "not-a-list"}},
            "not-a-dict",
        ]
        for resp in bad:
            with self.subTest(resp=resp):
                with self.assertRaises(F.FetchError):
                    F.extract_text(resp)

    def test_post_wraps_http_and_network_errors(self):
        with mock.patch.object(F, "get_token", return_value="tok"):
            err = urllib.error.HTTPError(
                F.MCP_URL, 401, "Unauthorized", {}, io.BytesIO(b"denied"))
            with mock.patch.object(F.urllib.request, "urlopen", side_effect=err):
                with self.assertRaises(F.FetchError) as cm:
                    F._post({"jsonrpc": "2.0", "id": 1})
                self.assertIn("401", str(cm.exception))
            err.close()
            with mock.patch.object(F.urllib.request, "urlopen",
                                   side_effect=OSError("network down")):
                with self.assertRaises(F.FetchError) as cm:
                    F._post({"jsonrpc": "2.0", "id": 1})
                self.assertIn("network down", str(cm.exception))

    def test_call_tool_raises_on_jsonrpc_error(self):
        with mock.patch.object(F, "initialize", return_value=None):
            with mock.patch.object(F, "_post", return_value={
                    "jsonrpc": "2.0", "id": 2, "error": {"code": -32000, "message": "fail"}}):
                with self.assertRaises(F.FetchError):
                    F.call_tool("order-list")

    def test_get_token_missing_raises(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(F.FetchError):
                F.get_token()
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(F.main(["bogus"]), 2)
            self.assertEqual(F.main(["probe", "--menu-prices"]), 2)


class TestOrderEnvelope(unittest.TestCase):
    def test_accepts_legitimate_empty_account(self):
        self.assertEqual(F._parse_order_list(empty_order_envelope({})), [])
        self.assertEqual(F._parse_order_list(empty_order_envelope({"list": []})), [])
        self.assertEqual(F._parse_order_list(order_envelope([])), [])
        self.assertEqual(F._parse_order_list(empty_order_envelope(None)), [])

    def test_rejects_protocol_and_schema_failures(self):
        cases = [
            "",
            "not json at all",
            envelope_text({"success": False, "code": 401, "message": "token"}),
            envelope_text({"success": True, "code": 0}),
            envelope_text({"success": True, "code": 0, "data": []}),
            envelope_text({"success": True, "code": 0, "data": {"foo": 1}}),
            envelope_text({"success": True, "code": 0, "data": {"list": "bad"}}),
        ]
        for text in cases:
            with self.subTest(text=text[:60]):
                with self.assertRaises(F.FetchError):
                    F._parse_order_list(text)


class TestTransform(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.dump = os.path.join(self.dir, "raw_dump.json")
        self.out = os.path.join(self.dir, "orders.json")

    def tearDown(self):
        self.tmp.cleanup()

    def _write_dump(self, dump):
        with open(self.dump, "w", encoding="utf-8") as f:
            json.dump(dump, f, ensure_ascii=False)

    def test_transform_writes_valid_orders(self):
        self._write_dump(valid_dump())
        with open(self.out, "w", encoding="utf-8") as f:
            f.write("OLD")
        with mock.patch.object(F, "collect_moments", return_value=[]):
            with contextlib.redirect_stdout(io.StringIO()):
                F.transform(dump_path=self.dump, out_path=self.out)
        with open(self.out, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(len(out["orders"]), 1)
        self.assertEqual(out["orders"][0]["total"], 36.0)
        self.assertEqual(len(out["nutrition"]), 2)
        self.assertEqual(out["coupons"]["claimable"], ["测试券"])
        self.assertFalse(os.path.exists(self.out + ".tmp"))

    def test_legit_empty_account_writes_empty_orders(self):
        dump = valid_dump()
        dump["order-list"] = empty_order_envelope({})
        self._write_dump(dump)
        with contextlib.redirect_stdout(io.StringIO()):
            F.transform(dump_path=self.dump, out_path=self.out)
        with open(self.out, encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(out["orders"], [])

    def test_failures_never_overwrite_existing_orders(self):
        bad_orders = dict(RAW_ORDER)
        bad_orders["createTime"] = "垃圾时间"
        no_items = dict(RAW_ORDER, orderProductList=[])
        cases = {
            "empty_order_text": {**valid_dump(), "order-list": ""},
            "http_sentinel": {**valid_dump(), "order-list": {"_http_error": 500}},
            "malformed_order_json": {**valid_dump(), "order-list": "## Original Response\n{oops"},
            "api_failed": {**valid_dump(), "order-list": envelope_text(
                {"success": False, "code": 500, "message": "server"})},
            "all_orders_bad_time": {**valid_dump(), "order-list": order_envelope([bad_orders])},
            "all_orders_no_items": {**valid_dump(), "order-list": order_envelope([no_items])},
            "missing_nutrition": {**valid_dump(), "list-nutrition-foods": ""},
            "bad_nutrition": {**valid_dump(), "list-nutrition-foods": "oops"},
        }
        for name, dump in cases.items():
            with self.subTest(case=name):
                self._write_dump(dump)
                with open(self.out, "w", encoding="utf-8") as f:
                    f.write("OLD-GOOD-CARD")
                with self.assertRaises(F.FetchError):
                    F.transform(dump_path=self.dump, out_path=self.out)
                with open(self.out, encoding="utf-8") as f:
                    self.assertEqual(f.read(), "OLD-GOOD-CARD")
                self.assertFalse(os.path.exists(self.out + ".tmp"))


class TestProbe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.dump = os.path.join(self.dir, "raw_dump.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_required_failure_aborts_and_preserves_old_dump(self):
        with open(self.dump, "w", encoding="utf-8") as f:
            f.write("OLD-DUMP")

        def fake_call(tool, arguments=None):
            if tool == "order-list":
                raise F.FetchError("HTTP 401")
            return "ok"

        with mock.patch.object(F, "call_tool", side_effect=fake_call):
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(F.FetchError):
                    F.probe(dump_path=self.dump)
        with open(self.dump, encoding="utf-8") as f:
            self.assertEqual(f.read(), "OLD-DUMP")

    def test_optional_failure_degrades_and_saves_dump(self):
        def fake_call(tool, arguments=None):
            if tool == "query-my-coupons":
                raise F.FetchError("optional down")
            return "ok-" + tool

        with mock.patch.object(F, "call_tool", side_effect=fake_call):
            with contextlib.redirect_stdout(io.StringIO()):
                F.probe(dump_path=self.dump)
        with open(self.dump, encoding="utf-8") as f:
            dump = json.load(f)
        self.assertEqual(dump["order-list"], "ok-order-list")
        self.assertEqual(dump["list-nutrition-foods"], "ok-list-nutrition-foods")
        self.assertIn("_error", dump["query-my-coupons"])

    def test_main_all_failure_returns_nonzero(self):
        with mock.patch.object(F, "probe", side_effect=F.FetchError("down")):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(F.main(["all"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
