# -*- coding: utf-8 -*-
"""编排层：把 ingest → domain → render 串起来，落盘产物。

这是唯一知道「整个流程长什么样」的地方；上面三层互不知道彼此存在。
"""
import json
import os
import sys
import tempfile

from . import config as C
from ._schema import ENGINE, SCHEMA_VERSION
from .domain import metrics
from .render import page
from .render.theme import DEFAULT_THEME, THEMES


class ReportError(ValueError):
    """输入/输出校验失败：拒绝生成可能误导或覆盖旧产物的报告。"""


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def detect_source(data, path):
    """判定 real / demo。宁可标 demo，也不要让观众误以为是真的。"""
    if data.get("demo") is True:
        return "demo"
    src = str(data.get("source", "")).lower()
    if any(k in src for k in ("sample", "demo", "演示", "mock", "fake")):
        return "demo"
    low = str(path).lower()
    if any(k in low for k in ("sample", "demo", "mock", "fake")):
        return "demo"
    return "real"


def _atomic_write(path, text):
    """同目录临时文件 + 原子替换；失败不破坏已有旧报告。"""
    out_dir = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(out_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".report-", suffix=".tmp", dir=out_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def generate(in_path, out_path, theme=None, engine=ENGINE, scenes=None,
             quiet=False, allow_empty=False):
    """端到端生成一份报告，返回 (out_path, summary dict)。

    防护规则
    --------
    * 输入缺少 orders / orders 非数组 → 报错；
    * 非空 orders 却全部无法解析（坏时间/空商品）→ 报错，不伪装成空态；
    * 合法空账号（orders=[]）在目标文件已存在时默认拒绝覆盖，需 ``allow_empty=True``；
    * 输入与输出路径相同 → 报错；写盘采用临时文件 + 原子替换。
    """
    if os.path.abspath(in_path) == os.path.abspath(out_path):
        raise ReportError("输入与输出路径相同，拒绝覆盖原始数据：%s" % in_path)
    theme = theme or DEFAULT_THEME
    if theme not in THEMES:
        raise ReportError("未知主题：%s（可选：%s）" % (theme, ", ".join(sorted(THEMES))))

    data = load_json(in_path)
    if not isinstance(data, dict):
        raise ReportError("输入文件格式错误：顶层必须是 JSON 对象")
    if "orders" not in data:
        raise ReportError("输入文件缺少 orders 字段，拒绝当作空账号处理")
    raw_orders = data.get("orders")
    if not isinstance(raw_orders, list):
        raise ReportError("输入文件 orders 字段必须是数组")

    model = metrics.build_model(data)
    if model is None and raw_orders:
        raise ReportError(
            "输入包含 %d 条订单，但全部缺少有效时间或商品，拒绝生成空态报告" % len(raw_orders)
        )
    if model is None:
        if os.path.exists(out_path) and not allow_empty:
            raise ReportError(
                "输入没有任何订单；目标 %s 已存在，默认拒绝用空态屏覆盖。"
                "若确实要生成空态报告，请加 --allow-empty 或指定新输出路径。" % out_path
            )

    source = detect_source(data, in_path)
    if model is not None:
        model["source"] = source
    else:
        # 空态也要带来源信息，供徽章渲染
        model = None

    html = page.build_html(
        model,
        theme=theme,
        enabled=_resolve_scenes(scenes),
        engine=engine,
    )
    _atomic_write(out_path, html)

    summary = {
        "out": out_path,
        "source": source,
        "engine": engine,
        "schema_version": SCHEMA_VERSION,
        "bytes": len(html.encode("utf-8")),
        "empty": model is None,
    }
    if model is not None:
        summary.update({
            "orders": model["overview"]["total_orders"],
            "spend": model["overview"]["total_spend"],
            "calories": model["overview"]["total_calories"],
            "persona": model["persona"]["main"],
        })
    if not quiet:
        _print_summary(summary)
    return out_path, summary


def _resolve_scenes(override):
    """命令行 --only/--skip 覆盖 config 的板块开关；未知板块名直接报错。"""
    enabled = dict(C.SCENES_ENABLED)
    if not override:
        return enabled
    only, skip = override
    known = set(enabled)
    if only:
        wanted = {s.strip() for s in only.split(",") if s.strip()}
        unknown = sorted(wanted - known)
        if unknown:
            raise ReportError("未知板块：%s（可选：%s）"
                              % (", ".join(unknown), ", ".join(sorted(known))))
        for k in enabled:
            enabled[k] = k in wanted
        # cover/outro 是叙事骨架，始终保留
        enabled["cover"] = enabled["outro"] = True
    if skip:
        names = {s.strip() for s in skip.split(",") if s.strip()}
        unknown = sorted(names - known)
        if unknown:
            raise ReportError("未知板块：%s（可选：%s）"
                              % (", ".join(unknown), ", ".join(sorted(known))))
        for s in names:
            enabled[s] = False
    return enabled


def _print_summary(s):
    if s["empty"]:
        print("[ok] %s  (无订单 → 空态引导屏, %d KB)" % (s["out"], s["bytes"] // 1024))
        return
    print("[ok] %s" % s["out"])
    print("     引擎 %s · schema %s · %d KB"
          % (s["engine"], s["schema_version"], s["bytes"] // 1024))
    print("     订单 %d 单 · ¥%.0f · %d kcal · 人格「%s」 · 来源 %s"
          % (s["orders"], s["spend"], s["calories"], s["persona"], s["source"]))
    if s["source"] == "demo":
        print("     提示：当前为演示数据，报告内已标注水印")


_USAGE = ("usage: generate_report.py [orders.json] [report.html] "
          "[--theme dark|light] [--only cover,overview] [--skip weekday] [--allow-empty]")


def _usage_error(msg):
    print("[err] %s" % msg, file=sys.stderr)
    print(_USAGE, file=sys.stderr)
    return 2


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__)
        print(_USAGE)
        return 0

    in_path, out_path = "orders.json", "report.html"
    theme, engine, only, skip = None, ENGINE, None, None
    allow_empty = False

    i = 0
    positional = []
    while i < len(argv):
        a = argv[i]
        if a == "--allow-empty":
            allow_empty = True; i += 1; continue
        if a in ("--theme", "--engine", "--only", "--skip"):
            if i + 1 >= len(argv) or argv[i + 1].startswith("-"):
                return _usage_error("%s 缺少参数值" % a)
            val = argv[i + 1]
            if a == "--theme":
                theme = val
            elif a == "--engine":
                engine = val
            elif a == "--only":
                only = val
            else:
                skip = val
            i += 2; continue
        if a.startswith("-"):
            return _usage_error("未知参数：%s" % a)
        positional.append(a); i += 1

    if len(positional) > 2:
        return _usage_error("位置参数过多：%s" % " ".join(positional[2:]))
    if positional:
        in_path = positional[0]
    if len(positional) > 1:
        out_path = positional[1]
    if not os.path.exists(in_path):
        print("[err] 找不到输入文件：%s" % in_path, file=sys.stderr)
        print("      先跑 python scripts/make_sample.py 生成演示数据，"
              "或 python scripts/fetch_orders.py all 拉真实订单。", file=sys.stderr)
        return 2
    if theme is not None and theme not in THEMES:
        return _usage_error("未知主题：%s（可选：%s）"
                            % (theme, ", ".join(sorted(THEMES))))
    if only is not None or skip is not None:
        try:
            _resolve_scenes((only, skip))
        except ReportError as e:
            return _usage_error(str(e))

    try:
        generate(in_path, out_path, theme=theme, engine=engine,
                 scenes=(only, skip), allow_empty=allow_empty)
    except ReportError as e:
        print("[err] %s" % e, file=sys.stderr)
        return 1
    except (ValueError, OSError) as e:
        print("[err] 生成失败：%s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
