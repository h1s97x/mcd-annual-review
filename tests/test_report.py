#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告产物自检测试（零依赖，纯标准库）。

覆盖四层：
  A. 产物约束——单文件、零外链、无残留占位符、HTML 闭合
  B. 叙事结构——章节顺序、动效契约挂载点、空态与徽章
  C. 图表——token 引用、缩到半栏后的可读性、网格不留死格子
  D. 主题/参数——主题切换、板块开关、引擎标识

全程跑在本地 sample_orders.json 上，不碰任何真实 MCP / 网络。

运行:
  python -m unittest tests.test_report -v
"""
import json
import math
import os
import re
import sys
import unittest
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from mcd_annual_review import cli, config                            # noqa: E402
from mcd_annual_review.domain import metrics                         # noqa: E402
from mcd_annual_review.render import charts, media, page, scenes             # noqa: E402

SAMPLE = os.path.join(ROOT, "sample_orders.json")


class _Closer(HTMLParser):
    """检查标签闭合是否平衡（构造期就能抓出模板拼接错误）。"""
    VOID = {"br", "hr", "img", "input", "meta", "link", "path", "circle", "rect",
            "line", "ellipse", "stop", "use", "polygon", "polyline", "source",
            "area", "col", "base", "wbr", "defs", "tspan"}

    def __init__(self):
        super().__init__()
        self.stack, self.errors = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        elif tag in self.stack:
            while self.stack and self.stack[-1] != tag:
                self.errors.append("未闭合 <%s>" % self.stack.pop())
            if self.stack:
                self.stack.pop()
        else:
            self.errors.append("多余 </%s>" % tag)


class _TileGrids(HTMLParser):
    """统计每个 ``.tiles`` 网格里放了几张卡（用来发现死格子）。

    ``<div class="tiles">`` 的列数是写死的（默认 2、``three`` 3、``one`` 1），
    卡数不是列数的整数倍就会空出格子。靠容器自己的 div 深度判边界：
    某个 ``</div>`` 到来时容器内已无未闭合的 div，那它就是容器的收尾。
    """

    def __init__(self):
        super().__init__()
        self.grids = []        # [(容器的 class, 卡数)]
        self._open = []        # [class, 卡数, 容器内未闭合的 div 数]

    def handle_starttag(self, tag, attrs):
        if tag != "div":
            return
        if self._open:
            self._open[-1][2] += 1
        parts = (dict(attrs).get("class") or "").split()
        if "tiles" in parts:
            self._open.append([dict(attrs).get("class") or "", 0, 0])
        elif self._open and "tile" in parts:
            self._open[-1][1] += 1

    def handle_endtag(self, tag):
        if tag != "div" or not self._open:
            return
        if self._open[-1][2] == 0:        # 这个 </div> 关的就是容器本身
            cls, n, _ = self._open.pop()
            self.grids.append((cls, n))
        else:
            self._open[-1][2] -= 1


def _sample_model():
    with open(SAMPLE, encoding="utf-8") as f:
        data = json.load(f)
    m = metrics.build_model(data)
    m["source"] = "demo"
    return m


def _scene_html(html, key):
    """按 data-scene 切出单屏 HTML，供逐屏断言（不看 CSS/JS 里的同名片段）。"""
    i = html.index('data-scene="%s"' % key)
    j = html.find('data-scene="', i + 1)
    return html[i:j if j != -1 else len(html)]


class TestArtifacts(unittest.TestCase):
    """A. 产物约束。"""

    @classmethod
    def setUpClass(cls):
        cls.html = page.build_html(_sample_model())

    def test_single_file_no_external_resources(self):
        self.assertEqual(re.findall(r'(?:src|href)\s*=\s*["\']https?://', self.html), [])
        self.assertNotIn("<link", self.html)
        self.assertNotIn("<img", self.html)
        # 唯一允许的 http 出现是 SVG 命名空间
        for url in re.findall(r"https?://[^\s\"')]+", self.html):
            self.assertIn("www.w3.org", url, "出现非命名空间的外部地址：%s" % url)

    def test_no_unrendered_placeholders(self):
        self.assertEqual(re.findall(r"%(?:[sdg]|[0-9.]*[sdg])", self.html), [])
        for marker in ("__ROOT_VARS__", "__THEMES__", "__DEFAULT_THEME__",
                       "__APP_NAME__", "__APP_SUBTITLE__"):
            self.assertNotIn(marker, self.html, "注入锚点没被替换：%s" % marker)

    def test_html_tags_balanced(self):
        c = _Closer()
        c.feed(self.html)
        self.assertEqual(c.errors, [])
        self.assertEqual(c.stack, [])

    def test_no_python_none_leaked(self):
        self.assertNotIn(">None<", self.html)

    def test_inline_css_and_js_present(self):
        self.assertIn("<style>", self.html)
        self.assertIn("<script>", self.html)
        self.assertIn("--accent:", self.html)     # 设计 token 已注入
        self.assertIn("McWrapped", self.html)     # 引擎 API 已暴露


class TestNarrative(unittest.TestCase):
    """B. 叙事结构与动效契约。"""

    @classmethod
    def setUpClass(cls):
        cls.model = _sample_model()
        cls.html = page.build_html(cls.model)

    def test_scene_order_matches_story(self):
        found = re.findall(r'data-scene="([a-z_]+)"', self.html)
        expected = [k for k, _ in scenes.SCENE_ORDER]
        self.assertEqual(found, expected)

    def test_scene_count_and_chapter_meta(self):
        metas = re.findall(r'data-chapter="(\d+)" data-chapter-name="([^"]+)"', self.html)
        self.assertEqual(len(metas), len(scenes.SCENE_ORDER))
        for _, name in metas:
            self.assertTrue(name and name != "!")

    def test_arch_window_framing(self):
        """拱形窗构图：内容装在拱门里；封面/尾声不加窗（整屏宣言）。

        参照掘金年度报告：数据屏统一用拱窗收拢视线，首尾两屏满幅呼吸。
        """
        h = page.build_html(self.model, theme="dark")
        pairs = re.findall(r'class="scene([^"]*)" data-scene="([a-z_]+)"', h)
        self.assertEqual(len(pairs), 12)
        arched = [k for c, k in pairs if "arched" in c]
        self.assertEqual(len(arched), 10, "拱窗屏数不对：%s" % arched)
        for key in ("cover", "outro"):
            self.assertNotIn(key, arched, "%s 不该加拱窗" % key)
        for key in ("overview", "persona", "story"):
            self.assertIn(key, arched)
        # 拱窗的样式必须真的存在
        self.assertIn(".scene.arched .scene-inner{", h)
        self.assertIn("--win-fill", h)

    def test_canvas_particles(self):
        """P2：粒子改用 canvas 绘制，不再往 DOM 里塞 span。"""
        self.assertIn('<canvas id="fx"', self.html)
        self.assertNotIn('class="particle"', self.html)
        self.assertNotIn("@keyframes floatUp", self.html)

    def test_web_audio_beat_synthesis(self):
        """P2：节拍音效用 Web Audio 实时合成，不加载任何音频文件（零外链）。"""
        for token in ("AudioContext", "createOscillator", "btnSound"):
            self.assertIn(token, self.html, "缺少音频相关实现：%s" % token)
        # 不能出现任何音频文件引用
        self.assertNotIn(".mp3", self.html)
        self.assertNotIn(".wav", self.html)
        self.assertNotIn(".ogg", self.html)

    def test_single_design_unit_typography(self):
        """版式只有**一个长度单位** --u（375×812 设计稿），纵向也用宽度缩放。

        这是本项目的取舍：版式只由**一个**尺度决定，纵向位移/间距/字号全写成
        --u 的倍数（都跟随宽度），不让高度连续参与排版。之前的写法让字号同时受
        vw 与 vh 约束，等于「每个视口生成一套新版式」，于是永远调不完也永远
        不像设计稿（实测 1280×720 下 time_of_day 溢出 231px）。

        （曾在此把它写成「参考某年度报告的动效源码」，但那句话没有可核实的
        出处，已按事实改成本项目的取舍。机型宽高比 2 档同理——它是本项目的
        自选做法，见 README「灵感与致谢」的「待核实来源」小节。）

        这里守住三件事：
        ① --u 按 min(宽比, 高比) 取小 —— 画布一定装得下，装不下时留边不裁内容；
        ② 字号全部是 --u 的倍数，不再依赖 vh；
        ③ 字号上不留 clamp 上下限 —— 下限一旦在极小视口顶住，比例就失真并溢出。
        """
        h = self.html
        self.assertIn("--u:min(calc(100vw / 375), calc(var(--vh100) / 812)", h)
        self.assertIn("--vh100", h)          # 移动端用 dvh 兜地址栏
        self.assertIn("100dvh", h)
        # 不能残留 vh 依赖的字号
        self.assertNotIn("--fs-hero:min(", h)
        self.assertEqual(re.findall(r"clamp\([^)]*--fs-", h), [],
                         "字号仍被 clamp 上下限约束，会在小视口顶住并溢出")
        # 桌面是另一套设计稿与另一套 --u
        self.assertIn("--u:min(calc(100vw / 1280), calc(var(--vh100) / 720)", h)

    def test_scene_motion_is_authored_not_generic(self):
        """动效是「作者化」的，不是给每个元素套同一个通用 pop。

        参考作品的动效质感来自设计师在 AE 里逐条排的关键帧。没有 AE 也能做：
        关键帧就是百分比 + transform，用无头浏览器逐帧渲染就能看片、改片。
        这里守住三件事：
        ① 拱窗有开幕动画——它是每屏最重要的构图动作，之前从第 0 帧就静止；
        ② 拱窗入场走**独立的 translate / scale 属性**，不能用 transform：
           `.scene-inner` 身上挂着视差的 transform，动画会把它整个顶掉
           （`both` 填充模式下甚至永久失效）；
        ③ 同一拍里的卡片错落入场，而不是四张一起"啪"地出现。
        """
        h = self.html
        for token in ("@keyframes winIn", "@keyframes ringIn",
                      "@keyframes riseIn", '[data-anim="rise"]'):
            self.assertIn(token, h, "缺少动效：%s" % token)
        m = re.search(r"@keyframes winIn\{(.*?)\}", h, re.S)
        self.assertIsNotNone(m, "找不到拱窗开幕的关键帧")
        self.assertIn("translate:", m.group(1))
        self.assertNotIn("transform:", m.group(1),
                         "拱窗入场用了 transform，会把视差顶掉")
        # 卡片错落
        self.assertIn(".tiles .tile:nth-child(4){--d:210ms;}", h)
        # 省电模式与 reduced-motion 下必须关掉拱窗动画
        self.assertIn("html.motion-off .scene.arched .scene-inner,", h)

    def test_desktop_two_column_split(self):
        """宽屏走独立双栏版式；窄屏靠 display:contents 让分栏层「透明」。

        同一份 DOM 服务两套版式，所以不存在两套模板会不同步的问题。
        """
        h = self.html
        n = h.count('class="scene-inner cols"')
        self.assertGreaterEqual(n, 8, "带分栏的屏太少，分栏标记可能丢了")
        self.assertEqual(h.count('class="col col-lead"'), n)
        self.assertEqual(h.count('class="col col-data"'), n)
        # 分栏标记本身不能漏进产物
        self.assertNotIn("<!--col-->", h)
        # 窄屏让分栏层失效、桌面才变两栏
        self.assertIn(".col{display:contents;}", h)
        self.assertIn(".scene-inner.cols{", h)
        # 封面/尾声是整屏宣言，不分栏
        cover = _scene_html(h, "cover")
        self.assertNotIn("col col-lead", cover)

    def test_sfx_follows_music_chord_and_grid(self):
        """提示音不带音高，且与配乐**同和弦、同周期**——这是「音效和 BGM 不搭」的根因修复。

        改之前是两套音高 + 两套时钟：
        - 提示音按节拍序号从固定五声音阶取音，外加一声固定 1760Hz 正弦；
        - `enter()` 固定弹 130.81Hz(C3)，不管当前和弦是 C / Am / F / G；
        - 演出走固定 460ms 的 setTimeout 链，配乐一拍 833ms —— 两个周期
          没有公约数，提示音会一轮轮"扫过"音乐的拍子，听起来就是两套节奏在打架。

        现在音高只有一个来源（配乐当前和弦），周期只有一个来源（配乐的一拍）。
        """
        h = self.html
        self.assertIn("createBufferSource", h)   # 干击 = 带通噪声，本身无音高
        self.assertIn("Music.chord()", h)        # 音高只从配乐和弦取
        self.assertIn("Music.beatSec()", h)      # 节拍周期跟配乐走
        self.assertIn("beatGapMs", h)
        self.assertIn("toNextBeat", h)
        # 旧的固定音高 / 独立音阶必须清干净
        # （注意别断言裸数字 "1760"——它可能撞上内联插画的 base64 数据）
        self.assertNotIn("SCALE[i % SCALE.length]", h)
        self.assertNotIn("tone(1760", h)
        self.assertNotIn("SCALE =", h)

    def test_report_shows_current_project_name(self):
        """报告里印的名字必须与项目当前的名字一致。

        踩过的坑：项目改名后 README / SKILL 更新了，报告本身却没跟上——
        封面胶囊还留着旧的字序（「McWrapped · 麦门年度账本」），
        分享卡片页脚还多一个「·」。现在名字只有一个来源（config.APP_*），
        这里守住「页面标题 / 封面胶囊 / 封面落款 / 分享卡片」印的是同一个名字。
        """
        h = self.html
        self.assertIn(config.APP_NAME, h)               # 封面与空态的胶囊
        self.assertIn(config.APP_SUBTITLE, h)           # 封面落款
        self.assertIn("<title>%s</title>" % config.APP_TITLE, h)
        self.assertIn('content="%s —— ' % config.APP_NAME, h)
        # 分享卡片页脚走的是 JS 注入，同样拿到当前名字
        self.assertIn('txt("%s", W / 2' % config.APP_NAME, h)
        # 旧字序 / 旧写法必须清干净
        for stale in ("McWrapped · 麦门年度账本", "麦门年度账本 · McWrapped"):
            self.assertNotIn(stale, h, "报告里还留着旧的项目名：%s" % stale)

    def test_background_music_is_synthesised_inline(self):
        """配乐同样零音频文件：实时合成 + lookahead 调度 + 封面上的入口。

        声音是「一路开关」——提示音与配乐共用一个 ♪，用户不必分辨两者。
        """
        for token in ("createBiquadFilter", "Music.start", "Music.resume",
                      "LOOKAHEAD", "btnMusicCover"):
            self.assertIn(token, self.html, "缺少配乐实现：%s" % token)
        # 依旧不许出现音频文件
        self.assertNotIn("data:audio", self.html)
        self.assertNotIn("<audio", self.html)

    def test_parallax_layers(self):
        """P2：转场时背景与内容分层位移（--par）。"""
        self.assertIn("--par", self.html)
        self.assertIn(".scene .backdrop{transform:translate3d", self.html)
        self.assertIn(".scene .scene-inner{transform:translate3d", self.html)

    def test_poster_export(self):
        """P2：分享卡片导出（canvas → PNG）+ 内联数据。"""
        self.assertIn("btnPoster", self.html)
        self.assertIn("btnPosterEnd", self.html)
        self.assertIn("buildPoster", self.html)
        # 数据必须内联且是合法 JSON（不外链、不额外请求）
        m = re.search(r'<script type="application/json" id="mcwData">(.*?)</script>',
                      self.html, re.S)
        self.assertIsNotNone(m, "缺少内联的分享卡片数据")
        data = json.loads(m.group(1))
        for k in ("orders", "persona", "year", "spend", "calories", "avg", "store"):
            self.assertIn(k, data, "分享卡片数据缺字段：%s" % k)
        # 卡片上的关键数字不能是 0 / 空——否则发出去是一张空名片
        self.assertGreater(data["orders"], 0)
        self.assertGreater(data["spend"], 0)
        self.assertGreater(data["avg"], 0)
        self.assertTrue(data["store"], "主场门店为空")
        self.assertTrue(data["persona"], "人格名为空")

    def test_outro_lists_coupon_names_without_links(self):
        """尾声把券名逐条列出来（而不是只报「还有 N 张」），且**不带链接**。

        「还有 6 张券」读者其实无感，列出来才知道有没有想吃的。
        但券名一律走纯文本：报告是单文件、零外链的，点券要去麦当劳 App，
        这个页面不该假装能点（也就不能出现 <a>）。
        """
        outro = _scene_html(self.html, "outro")
        names = self.model["coupons"]["claimable_names"]
        self.assertTrue(names, "演示数据没有券名，这屏就没东西可列")
        for n in names:
            self.assertIn(n, outro, "尾声没列出券名：%s" % n)
        self.assertIn("张券在麦麦省等你领：", outro)
        self.assertNotIn("<a ", outro, "券名被做成了可点的链接")

    def test_story_scene_present(self):
        """P1：叙事钩子屏（第一单 / 最晚一单 / 连续打卡）必须进叙事。"""
        self.assertIn('data-scene="story"', self.html)
        self.assertIn("那些具体的日子", self.html)
        self.assertEqual(len(re.findall(r'data-scene="([a-z_]+)"', self.html)), 12)

    def test_radar_and_heatmap_rendered(self):
        """README 承诺的人格雷达 + 时段热力图必须真的画出来。"""
        self.assertIn("消费人格雷达图", self.html)
        self.assertIn("时段与星期热力图", self.html)
        self.assertIn("chart-narrow", self.html)

    def test_animation_contract_hooks(self):
        self.assertGreaterEqual(self.html.count("data-count="), 6)
        for kind in ("draw", "grow", "fade", "scale", "slide", "pop"):
            self.assertIn('data-anim="%s"' % kind, self.html, "缺少动画类型 %s" % kind)
        self.assertIn("donut-seg", self.html)     # 环形描出
        self.assertIn("data-circ=", self.html)
        self.assertIn("data-len=", self.html)

    def test_staged_reveal_beats(self):
        """每屏内容按 data-beat 分段逐步演出。"""
        self.assertGreaterEqual(self.html.count("data-beat="), len(scenes.SCENE_ORDER) * 2)
        self.assertIn("buildBeats", self.html)
        self.assertIn("startBeats", self.html)
        self.assertIn("accelerate", self.html)
        self.assertIn("BEAT_GAP", self.html)

    def test_hero_data_layer_per_scene(self):
        """每屏都应有大字 + 数据（hero-num / data-count）。"""
        self.assertGreaterEqual(self.html.count("hero-num"), 6)

    def test_particles_present(self):
        self.assertGreaterEqual(self.html.count('data-particles="'), 8)

    def test_art_layer_matches_available_assets(self):
        """插画层：**一屏一插画**——报告里出现几屏，就出几张呼应主题的图。

        素材是增量补齐的（见 scripts/prepare_assets.py），所以这里断言的是
        「DOM 与场景表一致」而不是写死数量；某张素材缺失时那一屏自动不画，
        不会报错，也不会让别的屏跟着丢图。

        注意不能拿 ``media.available()`` 当基准：素材库里可能有**只服务某一屏
        形态**的图（如空态屏的 ``empty``），它不该出现在有订单的报告里。
        """
        arts = re.findall(r'class="art (art-[a-z]+)" data-art="([a-z_]+)"', self.html)
        keys = re.findall(r'data-scene="([a-z_]+)"', self.html)
        expected = [media.SCENE_ART[k] for k in keys
                    if media.SCENE_ART.get(k) and media.art_uri(media.SCENE_ART[k])]
        self.assertEqual([n for _slot, n in arts], expected)
        for _slot, name in arts:
            self.assertIn(name, media.available())
        # 插画必须是内联 data URI，不能是外链
        for uri in re.findall(r'background-image:url\((data:image/webp;base64,[^)]+)\)',
                              self.html):
            self.assertTrue(uri.startswith("data:image/webp;base64,"))
        # 老的自绘 SVG 简笔画必须已经清干净
        self.assertNotIn('class="deco"', self.html)
        self.assertNotIn("data-decor=", self.html)

    def test_engine_features_wired(self):
        for hook in ("prefers-reduced-motion", "matchMedia", "getTotalLength",
                     "requestAnimationFrame", "touchstart", "wheel", "keydown",
                     "localStorage"):
            self.assertIn(hook, self.html, "动效引擎缺少 %s" % hook)

    def test_navigation_and_replay_controls(self):
        """底部翻页条已移除；保留导轨 / 重播 / 省电 / 主题 / 加速提示。"""
        for hook in ('id="btnReplay"', 'id="btnMotion"', 'id="btnThemeTop"',
                     'id="rail"', 'id="advanceCue"'):
            self.assertIn(hook, self.html, "缺少控件 %s" % hook)
        for gone in ('id="btnPrev"', 'id="btnNext"', 'class="pager"'):
            self.assertNotIn(gone, self.html, "底部翻页条应已移除：%s" % gone)

    def test_cover_shows_no_personal_data_before_reveal(self):
        """封面即「授权屏」：翻开之前不出现任何个人数字。

        封面是最可能被截图、被转发、被投到大屏的一屏，必须是「给谁看都安全」
        的那一屏。数据从第一章开始才允许出现——这里守住这条线。
        """
        h = page.build_html(self.model, theme="dark")
        cover = _scene_html(h, "cover")
        self.assertNotIn("data-count=", cover)      # 没有滚动计数的大数字
        self.assertNotIn("hero-num", cover)
        self.assertNotIn('class="tile', cover)      # 没有数据卡
        self.assertNotIn('class="sub"', cover)      # 没有数据副标题
        self.assertIn("留下了多少瞬间", cover)        # 只提问，不报数
        # 数据确实在报告里，只是不在封面
        self.assertIn("次下单", _scene_html(h, "overview"))

    def test_cover_warns_before_sharing_real_data(self):
        """真实数据的封面必须提醒「这份文件能转发给谁」；演示数据则声明可放心转发。"""
        real = dict(self.model)
        real["source"] = "real"
        cover = _scene_html(page.build_html(real, theme="dark"), "cover")
        self.assertIn("本机从麦当劳 MCP 拉取", cover)
        self.assertIn("转发前请先删除或自行脱敏", cover)
        self.assertIn('class="footnote  warn"', cover)   # 警示要真的走红色样式
        self.assertNotIn("data-count=", cover)

        demo = _scene_html(page.build_html(self.model, theme="dark"), "cover")
        self.assertIn("可放心转发", demo)
        self.assertNotIn("转发前请先删除", demo)

    def test_cover_declares_local_only_provenance(self):
        """授权走终端：封面只声明「本机生成、未上传」，且不出现任何输入凭据的控件。

        Token 不能进这个文件——没有后端承接，落进浏览器就是纯漏。
        """
        for src in ("demo", "real"):
            m = dict(self.model)
            m["source"] = src
            cover = _scene_html(page.build_html(m, theme="dark"), "cover")
            self.assertIn("本机生成、未上传", cover)
            self.assertNotIn("<input", cover)
            self.assertNotIn("MCD_MCP_TOKEN", cover)

    def test_music_autostarts_on_start_but_respects_refusal(self):
        """「翻开账本」= 同意进入完整体验 → 配乐起；但用户明确关过就不强推。"""
        self.assertIn("soundRefused", self.html)
        self.assertIn("!soundEnabled() && !soundRefused()", self.html)

    def test_empty_state_documents_the_token_path(self):
        """授权路径必须在产品里说清：Token 交给终端脚本，不交给这个网页。"""
        h = page.build_html(None)
        self.assertIn("MCD_MCP_TOKEN", h)
        self.assertIn("不会离开这台电脑", h)

    def test_demo_badge(self):
        self.assertIn("演示数据", self.html)
        self.assertIn("badge demo", self.html)

    def test_empty_state_renders_guide(self):
        h = page.build_html(None)
        self.assertIn("<html", h)
        self.assertIn("还没开始书写", h)
        self.assertNotIn(">None<", h)

    def test_empty_state_has_its_own_illustration(self):
        """空态屏也要有插画——它是**唯一**原本没有配图的一屏。

        空账本 + 笔呼应「故事还没开始书写」。素材在就在，缺了也只是不画，
        所以这条断言兼作「新素材真的接上了」的挂钩。
        """
        self.assertIn('data-art="empty"', page.build_html(None))
        self.assertNotIn('data-art="empty"', self.html)   # 有订单的报告里不该出现

    def test_real_source_no_demo_badge(self):
        m = dict(self.model)
        m["source"] = "real"
        h = page.build_html(m)
        self.assertIn("麦当劳 MCP 实时数据", h)
        self.assertNotIn("badge demo", h)


class TestCharts(unittest.TestCase):
    """C. 图表：token 引用与「缩到半栏还读得清」。"""

    #: 不是主题 token，而是 JS / CSS 在运行时写进去的变量（自带 var() 兜底值）。
    RUNTIME_VARS = {"--len", "--delay", "--circ", "--offset", "--par"}

    @classmethod
    def setUpClass(cls):
        cls.html = page.build_html(_sample_model())

    def _all_charts(self):
        return "".join([
            charts.line_chart([1, 2, 3], ["a", "b", "c"], baseline=2),
            charts.hbar_chart([{"name": "x", "value": 1}]),
            charts.vbar_chart([{"label": "周一", "count": 2}]),
            charts.donut_chart([{"name": "x", "spend": 1}]),
            charts.radar_chart([{"label": "a", "value": 1}] * 3),
            charts.heatmap_chart({"rows": ["早"], "cols": ["周一"],
                                  "grid": [[1]], "max": 1}),
        ])

    def test_charts_only_reference_defined_tokens(self):
        """图表引用的 CSS 变量必须真的被定义过。

        踩过的坑：折线图的预算虚线写 ``stroke="var(--warn)"``，而 ``--warn``
        从来没在主题里定义过 —— SVG 拿到非法的 stroke 值等于 ``none``，
        于是**整条虚线根本不画**，而下方文案还在说「虚线为建议周预算 7,000」，
        读者只看到一句无凭无据的说明（被直接问"虚线在哪里？"）。
        柱状图也踩过 ``var(--panel2)``（正确键名是 ``--panel-2``），
        非最高柱的柱身直接没有填充色。
        """
        defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", self.html))
        used = set(re.findall(r"var\((--[a-z0-9-]+)", self._all_charts()))
        missing = sorted(used - defined - self.RUNTIME_VARS)
        self.assertEqual(missing, [], "图表引用了没定义的变量：%s" % missing)

    def test_flat_chart_type_survives_half_column_scaling(self):
        """「宽而扁」的图（viewBox 宽 720）在半栏里只缩放到 ~0.6 倍。

        图是按 viewBox 等比缩放的，所以图内字号写 10 渲染出来只有 6px ——
        这是「右边的图太小太糊」的根因。这里守住字号与线宽的下限。
        """
        svg = charts.line_chart([1, 2, 3], ["a", "b", "c"], baseline=2)
        sizes = [float(s) for s in re.findall(r'font-size="([\d.]+)"', svg)]
        widths = [float(s) for s in re.findall(r'stroke-width="([\d.]+)"', svg)]
        self.assertTrue(sizes and widths)
        self.assertGreaterEqual(min(sizes), 16, "图内刻度字号太小，半栏渲染后会糊")
        self.assertGreaterEqual(min(widths), 1.4, "网格线太细，缩小后基本看不见")
        self.assertGreaterEqual(max(widths), 4, "数据线太细，缩小后几乎看不见")

    def test_tile_grids_have_no_empty_slots(self):
        """数据卡网格不能留死格子。

        ``.tiles`` 的列数是写死的（默认两列），卡数不是列数的整数倍就会
        空出格子。踩过的坑：第二章「真金白银」右栏只有两张卡，却套了三列的
        ``.tiles.three`` —— 右栏 1/3 是一片空白，看上去像没做完。
        """
        g = _TileGrids()
        g.feed(self.html)
        self.assertTrue(g.grids, "没解析到任何数据卡网格")
        for cls, n in g.grids:
            parts = cls.split()
            if "dense" in parts:      # auto-fit，卡数随便
                continue
            cols = 3 if "three" in parts else (1 if "one" in parts else 2)
            self.assertEqual(n % cols, 0,
                             "「%s」里有 %d 张卡，会空出格子" % (cls, n))

    def test_spend_scene_fills_its_data_column(self):
        """第二章右栏不能只有两张孤零零的卡。

        （class 要连着 section 一起取：``_scene_html`` 从 ``data-scene`` 起切，
        class 在它前面，单看切片会读到**下一屏**的 class。）
        """
        tag = re.search(r'<section class="([^"]*)" data-scene="spend"', self.html)
        self.assertIsNotNone(tag, "没有第二章的 section")
        self.assertIn("wide-data", tag.group(1))
        spend = _scene_html(self.html, "spend")
        self.assertNotIn('class="tiles three"', spend)
        self.assertIn('class="chart-box"', spend)

    def test_data_column_charts_fill_the_column_height(self):
        """数据栏里的图不能是「窄扁条」——矮出来的那截就是肉眼看到的「空位」。

        右栏的图按 viewBox 等比缩放，图高完全由生成器里的常量决定：
        排行图是「行距 × 行数」，柱状图就是 H 本身。行距 46 时 5 行的排行图
        在桌面只渲染出 ~186px；柱状图 H=240 时 7 根柱子只有 ~179px ——
        而同屏文案栏有 ~350~383px，右栏于是上下各空出一大截
        （第七章和第五章都被评价为「右边空位太多，图片太小」）。

        下面按 deck.css 的桌面设计稿（1280×720，--u = 1px）手算：
        .scene.arched 的 padding 14、拱窗 1180 − 58×2、分栏 gap 56、
        .wide-data 的 0.86:1.14、--pad-box 18、.chart-box 边框 1。
        测试里没有排版引擎，所以这是个代理指标，只钉住「别退化成窄扁条」。
        """
        content = min(1180, 1280 - 2 * 14) - 2 * 58
        svg_w = (content - 56) * 1.14 / 2 - 2 * 18 - 2
        cases = (
            ("排行图 5 行", charts.hbar_chart(
                [{"name": "双层吉士汉堡", "count": 5 - i} for i in range(5)])),
            ("柱状图 7 根", charts.vbar_chart(
                [{"label": "周一", "count": i + 1} for i in range(7)])),
        )
        for tag, svg in cases:
            m = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg)
            rendered = svg_w * int(m.group(2)) / int(m.group(1))
            self.assertGreaterEqual(
                rendered, 260, "%s 只渲染出 %.0fpx，数据栏会显得空" % (tag, rendered))

    def test_bar_charts_have_visible_colors(self):
        """柱子的填充色必须在两个主题下都真的看得见。

        踩过两次：
        1. 非最高柱写 ``var(--panel2)``（正确键名是 ``--panel-2``）——
           ``fill`` 拿到非法值会**回落到继承的黑色**，整排柱子变成黑块；
        2. 改对键名后，``--panel-2`` 在亮色主题下是 ``#FFF3E0``，
           铺在 ``.chart-box`` 的白底上等于看不见 —— 从一个 bug 换成另一个。
        所以非最高柱走一层低透明度的 ``--muted``（两个主题都是暖灰），
        并且不许再出现 panel 系颜色当填充。
        """
        svg = charts.vbar_chart([{"label": "周一", "count": 9},
                                 {"label": "周二", "count": 3}])
        fills = re.findall(r'<rect[^>]*fill="([^"]+)"', svg)
        self.assertEqual(fills[0], "var(--accent)")      # 最高柱：强调色
        self.assertEqual(fills[1], "var(--muted)")       # 其余：中性暖灰
        self.assertTrue(all("panel" not in f for f in fills),
                        "柱子又用回 panel 系底色了，亮色主题下会看不见：%s" % fills)

    def test_weekly_chart_is_actually_weekly(self):
        """折线图的每个点必须是一整周，不是一个时间点。

        踩过的坑：``week_start`` 没归零，订单时间带时分秒，于是同一个周一的
        12:30 和 18:00 变成两个桶 —— 57 天的数据被切成 38 个"周"，
        每周只剩一两单、热量摊薄成两三百，周预算虚线看上去高得离谱，
        横轴标签还重复（「8/17」出现 4 次），像"按天画却标了周"。
        """
        model = _sample_model()
        labels = model["weekly"]["labels"]
        span = model["period"]["span_days"]
        self.assertLessEqual(len(labels), span // 7 + 2,
                             "周数远多于实际周数，分桶键没归零")
        self.assertEqual(len(labels), len(set(labels)), "周标签重复")

    def test_calories_footnote_matches_the_chart(self):
        """脚注说「虚线」时，图里必须真的有一条虚线。

        两类坑都踩过：
        1. ``--warn`` 没定义 → 虚线根本不画，脚注却还在说「虚线为建议周预算」；
        2. 预算远高于每一周时是**故意不画**的（见 charts.shows_baseline），
           这时脚注必须换成"最高一周 vs 预算"的说法。
        """
        cal = _scene_html(self.html, "calories")
        has_dash = 'stroke-dasharray="13 9"' in cal
        foot = re.search(r'class="footnote[^"]*"[^>]*>(.*?)</div>', cal, re.S)
        self.assertIsNotNone(foot)
        self.assertEqual(has_dash, "虚线" in foot.group(1),
                         "脚注和图里的虚线对不上：图里有线=%s" % has_dash)

    def test_donut_segments_tile_the_ring(self):
        """环形图的几段必须首尾相接、不重不漏地铺满整圈。

        铺不满就会露出空轨道（那圈浅灰），读者会以为「还有一大块没统计」。
        """
        cats = _sample_model()["categories"]
        svg = charts.donut_chart(cats, "spend", center_label="总花费", unit="¥")
        circ = 2 * math.pi * 88

        spans = []
        for tag in re.findall(r'<circle class="donut-seg".*?/>', svg, re.S):
            dash = float(re.search(r'stroke-dasharray="([\d.]+) ', tag).group(1))
            off = float(re.search(r'stroke-dashoffset="(-?[\d.]+)"', tag).group(1))
            spans.append((-off, -off + dash))        # 起点 = -dashoffset
        self.assertEqual(len(spans), len(cats))

        self.assertAlmostEqual(sum(b - a for a, b in spans), circ, delta=0.5)
        for a, b in zip(spans, spans[1:]):
            self.assertAlmostEqual(a[1], b[0], delta=0.5,
                                   msg="扇区之间有缝或重叠：%s / %s" % (a, b))

    def test_donut_growth_keeps_each_segment_start_fixed(self):
        """环形图的生长动画必须是「起点钉死、只长长度」。

        环形的 dasharray 是「实线 + 空档 = 整圈」，用 dashoffset 去做位移动画时，
        四段的收尾值都会落在同一个 ``circ - len`` 上 —— 四段于是**全部从 12 点
        开始画、层层叠在一起**，屏幕上只剩最长的那一段，其余位置露出空轨道。
        第四章就因此被问过「剩下那一大半是有内容还是没内容」。
        所以：JS 给的是累加起点 ``--start``，动画属性是 dasharray。
        """
        script = self.html[self.html.index("<script>"):]
        self.assertIn('setProperty("--start"', script)      # 累加出来的起点
        self.assertIn('setProperty("--len"', script)        # 只长长度
        self.assertNotIn('setProperty("--offset"', script)  # 旧的"终点"写法已绝迹
        self.assertIn("transition:stroke-dasharray", self.html)


class TestThemeAndOptions(unittest.TestCase):
    """D. 主题与参数化。"""

    @classmethod
    def setUpClass(cls):
        cls.model = _sample_model()

    def test_theme_switch_changes_tokens(self):
        dark = page.build_html(self.model, theme="dark")
        light = page.build_html(self.model, theme="light")
        self.assertIn('data-theme="dark"', dark)
        self.assertIn('data-theme="light"', light)
        self.assertNotEqual(dark, light)
        # 麦当劳品牌色：金黄拱门 #FFC72C / 麦当劳红 #DA291C
        self.assertIn("--bg:#17110C", dark)          # 暖焦糖黑
        self.assertIn("--accent:#FFC72C", dark)      # 金黄拱门（深色主色）
        self.assertIn("--accent-2:#DA291C", dark)    # 麦当劳红
        self.assertIn("--bg:#FFF8EC", light)         # 奶油白
        self.assertIn("--accent:#DA291C", light)     # 亮色以红为主色
        self.assertIn("--arch:#FFC72C", light)       # 拱门弧线始终金黄

    def test_no_legacy_p5r_visuals(self):
        """形状语言已换成拱门/圆角：不该再出现斜切色块与旧品牌色。"""
        h = page.build_html(self.model, theme="dark")
        for legacy in ("--slab:", ".slabs", 'data-anim="slash"', "#E60012"):
            self.assertNotIn(legacy, h, "残留 P5R 视觉：%s" % legacy)
        # 背景不残留早期那套「多条低透明度弧线 + 波点」的脏背景
        for noise in ('class="dots"', 'class="arches"', 'class="strokes"',
                      'class="arch-mark"'):
            self.assertNotIn(noise, h, "背景残留杂乱装饰：%s" % noise)

    def test_each_screen_has_own_backdrop(self):
        """每屏一套背景构图（同一套母题，不同编排），不能 12 屏都一样。"""
        h = page.build_html(self.model, theme="dark")
        bds = re.findall(r'class="backdrop bd-([a-z_]+)"', h)
        self.assertEqual(bds, ["cover", "overview", "spend", "calories",
                               "category", "top_items", "time_of_day",
                               "weekday", "story", "highlights", "persona",
                               "outro"])
        self.assertEqual(len(set(bds)), len(bds), "存在重复的背景构图")

    def test_scene_toggle(self):
        h = page.build_html(self.model,
                            enabled={"cover": True, "outro": True, "overview": True})
        found = re.findall(r'data-scene="([a-z_]+)"', h)
        self.assertEqual(found, ["cover", "overview", "outro"])

    def test_cli_resolves_only_and_skip(self):
        only = cli._resolve_scenes(("cover,calories", None))
        self.assertTrue(only["calories"])
        self.assertTrue(only["cover"])
        self.assertTrue(only["outro"])           # 叙事骨架始终保留
        self.assertFalse(only["weekday"])
        skip = cli._resolve_scenes((None, "weekday"))
        self.assertFalse(skip["weekday"])
        self.assertTrue(skip["overview"])

    def test_source_detection(self):
        self.assertEqual(cli.detect_source({"source": "sample (演示数据)"}, "x.json"), "demo")
        self.assertEqual(cli.detect_source({}, "sample_orders.json"), "demo")
        self.assertEqual(cli.detect_source({"source": "mcd-mcp"}, "orders.json"), "real")

    def test_end_to_end_generate(self):
        out = os.path.join(ROOT, "report.test.html")
        try:
            path, summary = cli.generate(SAMPLE, out, quiet=True)
            self.assertTrue(os.path.exists(path))
            self.assertEqual(summary["source"], "demo")
            self.assertGreater(summary["orders"], 0)
            self.assertGreater(summary["bytes"], 20000)
            with open(path, encoding="utf-8") as f:
                self.assertIn("</html>", f.read())
        finally:
            if os.path.exists(out):
                os.remove(out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
