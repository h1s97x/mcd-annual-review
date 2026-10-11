/* =========================================================================
   deck.js · McWrapped 动效引擎（零依赖，原生 JS）
   不认识任何业务概念，只通过 DOM 的 data-* 契约工作。

   核心行为：**逐步演出（staged reveal）+ 点击加速**
   - 进入一屏后，把带 data-anim 的元素按 data-beat 顺序一段段播放；
   - 播放中「点击/滚轮/方向键/触摸」= 加速：立即显示本屏剩余内容；
   - 全部显示完后再触发 = 翻到下一屏。

   其余职责：数字滚动、图表描边/生长、转场、粒子、主题、省电模式、重播。
   ========================================================================= */
(function () {
  "use strict";

  var mqReduce = window.matchMedia
    ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  var reduce = mqReduce ? mqReduce.matches : false;

  /* ------------------------------------------------------------ DOM */
  var stage = document.getElementById("stage");
  var track = document.getElementById("track");
  if (!stage || !track) return;
  var scenes = Array.prototype.slice.call(track.querySelectorAll(".scene"));
  var rail = document.getElementById("rail");
  var bar = document.getElementById("progressBar");
  var chapter = document.getElementById("chapterLabel");
  var hint = document.getElementById("hint");
  var cue = document.getElementById("advanceCue");
  var total = scenes.length;
  if (!total) return;

  var visited = new Array(total);
  var index = 0;
  var motionOn = !reduce;
  var hintTimer = null;

  /* 逐步演出的状态机 */
  var beats = [];        /* 本屏所有节拍（元素数组的数组） */
  var beatAt = 0;        /* 已播到第几拍 */
  var beatTimer = null;  /* 下一拍的定时器 */
  var playing = false;   /* 是否正在逐步播放 */

  var BEAT_GAP = 460;    /* 无配乐时的拍间隔（ms），营造"一点一点" */
  var FIRST_GAP = 260;   /* 进屏到第一拍的延迟 */

  /* 演出节拍与配乐**同周期**
     ------------------------
     这是"音效和 BGM 不搭"里最刺耳的那部分：演出用的是固定 460ms 的
     setTimeout 链（还会随主线程负载漂移），配乐的一拍是 833ms（BPM 72）。
     两个周期没有公约数，提示音就会一轮一轮地"扫过"音乐的拍子——
     耳朵听到的是两套节奏在打架。
     解法不是去对齐相位，而是**让周期相同**：配乐开着时，间隔取音乐
     一拍的一半（417ms，正好是垫音/铃声的八分音符格），漂移感随之消失。
     剩下一个固定的小相位差，对无音高的干击来说听不出来。 */
  function beatGapMs() {
    return Music.isOn() ? Math.round(Music.beatSec() * 500) : BEAT_GAP;
  }

  /* 进屏第一拍尽量落在音乐网格上。
     但等待有上限：宁可差半拍，也不能"翻页之后画面半天不动"。 */
  function firstBeatGapMs() {
    if (!Music.isOn()) return FIRST_GAP;
    var w = Math.round(Music.toNextBeat() * 1000);
    return (w > 0 && w <= 220) ? w : FIRST_GAP;
  }

  var THEMES = __THEMES__;
  var DEFAULT_THEME = "__DEFAULT_THEME__";

  /* ============================================================ 主题 */
  function applyTheme(name) {
    var t = THEMES[name] || THEMES[DEFAULT_THEME];
    var r = document.documentElement;
    for (var k in t) {
      if (Object.prototype.hasOwnProperty.call(t, k)) {
        r.style.setProperty("--" + k, t[k]);
      }
    }
    r.setAttribute("data-theme", name);
    try { localStorage.setItem("mcdwrapped.theme", name); } catch (e) {}
  }
  function toggleTheme() {
    var cur = document.documentElement.getAttribute("data-theme") || DEFAULT_THEME;
    applyTheme(cur === "dark" ? "light" : "dark");
  }

  /* ============================================================ 粒子（canvas）
     早期版本给每屏塞十几个 DOM span 各跑一条 CSS 上浮动画；
     canvas 版只跑一个 rAF 循环，还能做物理：上浮 + 侧摆 + 呼吸 + 鼠标斥力。
     颜色从 CSS 变量读，切主题时跟着变。 */
  var FX = (function () {
    var cv = document.getElementById("fx");
    if (!cv || !cv.getContext) {
      return { seed: function () {}, stop: function () {} };
    }
    var ctx = cv.getContext("2d");
    var ps = [], raf = null, W = 0, H = 0, dpr = 1;
    var pointer = { x: -9999, y: -9999 };
    var gold = "#FFC72C", red = "#DA291C";

    function readColors() {
      var cs = window.getComputedStyle(document.documentElement);
      gold = (cs.getPropertyValue("--particle") || "").trim() || gold;
      red = (cs.getPropertyValue("--arch-2") || "").trim() || red;
    }

    function resize() {
      dpr = Math.min(2, window.devicePixelRatio || 1);
      W = cv.clientWidth; H = cv.clientHeight;
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function seed(scene) {
      var n = parseInt(scene.dataset.particles || "0", 10);
      readColors();
      if (!W) resize();
      ps = [];
      for (var i = 0; i < n; i++) {
        ps.push({
          x: Math.random() * W,
          y: H + 20 + Math.random() * H * 0.5,
          r: 1.2 + Math.random() * 3.4,
          vy: -(0.14 + Math.random() * 0.40),
          vx: (Math.random() - 0.5) * 0.16,
          ph: Math.random() * 6.283,
          sp: 0.008 + Math.random() * 0.014,
          op: 0.16 + Math.random() * 0.40,
          hot: Math.random() < 0.22          /* 少量红色点缀 */
        });
      }
      if (n && motionOn) run(); else stop();
    }

    function step() {
      ctx.clearRect(0, 0, W, H);
      for (var i = 0; i < ps.length; i++) {
        var p = ps[i];
        p.ph += p.sp;
        p.y += p.vy;
        p.x += p.vx + Math.sin(p.ph) * 0.22;
        /* 鼠标斥力：轻轻推开，不要"炸开" */
        var dx = p.x - pointer.x, dy = p.y - pointer.y;
        var d2 = dx * dx + dy * dy;
        if (d2 < 9000 && d2 > 0.01) {
          var d = Math.sqrt(d2);
          var f = (1 - d2 / 9000) * 0.9;
          p.x += (dx / d) * f;
          p.y += (dy / d) * f;
        }
        if (p.y < -30) { p.y = H + 20 + Math.random() * 60; p.x = Math.random() * W; }
        ctx.globalAlpha = Math.max(0, p.op * (0.62 + 0.38 * Math.sin(p.ph * 1.7)));
        ctx.fillStyle = p.hot ? red : gold;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, 6.283);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
      raf = window.requestAnimationFrame(step);
    }

    function run() { if (!raf) raf = window.requestAnimationFrame(step); }
    function stop() {
      if (raf) { window.cancelAnimationFrame(raf); raf = null; }
      ctx.clearRect(0, 0, W, H);
    }

    window.addEventListener("resize", resize);
    if (!window.matchMedia || window.matchMedia("(hover: hover)").matches) {
      window.addEventListener("mousemove", function (e) {
        pointer.x = e.clientX; pointer.y = e.clientY;
      }, { passive: true });
      window.addEventListener("mouseleave", function () {
        pointer.x = -9999; pointer.y = -9999;
      });
    }
    return { seed: seed, stop: stop, resize: resize };
  })();

  function seedParticles(scene) {
    if (!motionOn) { FX.stop(); return; }
    FX.seed(scene);
  }

  /* ============================================================ 声音总线
     **不加载任何音频文件**——单文件零外链是硬规矩，所以节拍提示音与背景配乐
     全部用 Web Audio 实时合成，产物里一个字节的音频数据都没有。
     全页共用**一个** AudioContext：浏览器对同时存在的 ctx 数量有限制，
     而且 Beat 与 Music 各建一个的话音量还要各调一遍。
     两条子总线（Beat / Music）分开，是为了让"提示音"和"配乐"各自有音量档位。 */
  var Sound = (function () {
    var ctx = null, master = null;

    function ensure() {
      if (ctx) {
        if (ctx.state === "suspended") { try { ctx.resume(); } catch (e) {} }
        return ctx;
      }
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      try { ctx = new AC(); } catch (e) { return null; }
      master = ctx.createGain();
      master.gain.value = 1;
      master.connect(ctx.destination);
      return ctx;
    }

    return {
      ctx: function () { return ensure(); },
      master: function () { return master; },
      /* 标签页进后台：整条总线挂起。省电是一方面，更主要的是
         后台节流会让调度器一次吐出十几小节，回到前台就是一阵爆音。 */
      release: function () {
        if (ctx && ctx.state === "running") { try { ctx.suspend(); } catch (e) {} }
      }
    };
  })();

  /* ============================================================ 提示音
     它只负责"打点"，**不携带音高**：一小段带通噪声，像闭镲 / 木鱼。

     以前这里是「按节拍序号从固定五声音阶取音 + 一声 1760Hz 正弦」，
     等于给配乐硬加了一条独立旋律线——叠加在垫音和铃声上，两套音高
     逻辑互相打架，这就是"音效和 BGM 不搭"的主要来源。
     改成无音高的干击之后，它在和声上不可能出错，而且打击类的声音
     即便略偏网格也远不像错音那样刺耳。

     真正需要音高的两处——每屏第一拍的铃声、翻页的低音——都改成
     **从配乐当前和弦里取音**（Music.chord()），于是永远协和。 */
  var Beat = (function () {
    var on = false, bus = null, noise = null;

    function busNode() {
      var ctx = Sound.ctx();
      if (!ctx) return null;
      if (!bus) {
        bus = ctx.createGain();
        bus.gain.value = 0.5;
        bus.connect(Sound.master());
      }
      return bus;
    }

    /* 噪声缓冲只生成一次，之后每拍复用（零外部资源，内存里几 KB） */
    function noiseBuf(ctx) {
      if (noise) return noise;
      var n = Math.max(1, Math.floor(ctx.sampleRate * 0.05));
      noise = ctx.createBuffer(1, n, ctx.sampleRate);
      var d = noise.getChannelData(0);
      for (var i = 0; i < n; i++) d[i] = Math.random() * 2 - 1;
      return noise;
    }

    /* 干击：带通噪声，短促、无音高 */
    function tap(vol) {
      if (!on) return;
      var ctx = Sound.ctx(), b = busNode(), t;
      if (!ctx || !b) return;
      var src, bp, g;
      try {
        src = ctx.createBufferSource();
        bp = ctx.createBiquadFilter();
        g = ctx.createGain();
      } catch (e) { return; }
      src.buffer = noiseBuf(ctx);
      bp.type = "bandpass"; bp.frequency.value = 3600; bp.Q.value = 1.1;
      t = ctx.currentTime;
      g.gain.setValueAtTime(vol, t);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.06);
      src.connect(bp); bp.connect(g); g.connect(b);
      try { src.start(t); src.stop(t + 0.09); } catch (e) {}
    }

    function tone(freq, dur, vol, type) {
      if (!on) return;
      var ctx = Sound.ctx(), b = busNode(), t;
      if (!ctx || !b) return;
      var o, g;
      try {
        o = ctx.createOscillator(); g = ctx.createGain();
      } catch (e) { return; }
      o.type = type || "triangle";
      o.frequency.value = freq;
      t = ctx.currentTime;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(vol, t + 0.014);
      g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
      o.connect(g); g.connect(b);
      try { o.start(t); o.stop(t + dur + 0.06); } catch (e) {}
    }

    /* 从配乐**当前**和弦取音；配乐没开时 Music.chord() 会回落到 C 大三和弦，
       所以这里不需要分支——音高来源只有一个。 */
    function chordTone(step, oct) {
      var ch = Music.chord();
      return ch[step % ch.length] * (oct || 1);
    }

    return {
      isOn: function () { return on; },
      on: function () { on = true; Sound.ctx(); },
      off: function () { on = false; },
      beat: function (i) {
        if (!on) return;
        tap(i === 0 ? 0.05 : 0.038);
        /* 只有每屏第一拍给一记**和弦铃声**：那是"开幕"的重音，
           需要音高来标记；其余各拍纯打点，免得把配乐的旋律盖住。 */
        if (i === 0) tone(chordTone(3, 4), 0.55, 0.045, "triangle");
      },
      /* 翻页：一声低音，取**当前和弦的根音**。
         以前固定写 130.81(C3)：垫音走到 F / G 时，那就是个错音。
         音量**低于**第一拍的铃声——它是"翻页的手感"，是底噪般的质感，
         重音应该由铃声来担。原来两者音量写反了，翻页反而更抢耳。 */
      enter: function () {
        if (on) tone(chordTone(0, 2), 0.34, 0.028, "sine");
      }
    };
  })();

  /* ============================================================ 背景配乐
     同样是实时合成，零音频文件。织体刻意简单、音量刻意低：
     一层柔和的和声垫 + 一串淡淡的铃声旋律，I–vi–IV–V 慢速循环。
     它负责"氛围"，不负责"抢戏"——年度报告是拿来看数字的，配乐只是底色。

     铃声的音高**全部取自当前和弦**，所以无论如何错拍都不会跑调；
     这也是为什么敢用一个 4 小节无限循环而不做完整编曲。

     浏览器的自动播放策略要求先有用户手势，且不请自来的声音最招人烦，
     所以只在用户显式开启后才发声（封面按钮 / 右上角 ♪）。
     调度用"提前量"模式（lookahead）：定时器只负责提前排音符，
     音符本身挂在 AudioContext 的时间轴上，因此不会被 setInterval 的抖动带跑。 */
  var Music = (function () {
    var on = false, bus = null, timer = null, bar = 0, nextTime = 0;
    var BPM = 72, BEAT = 60 / BPM, BAR = BEAT * 4;
    var LOOKAHEAD = 0.8, TICK = 150, VOL = 0.9;
    /* 已排进时间轴的小节队列，用来回答「此刻正在响的是哪个和弦」。
       不能只用 bar 变量：调度器会提前 0.8s 排音符，bar 指向的是**未来**那一小节。 */
    var sched = [];

    /* I–vi–IV–V（C 大调）。直接写频率而不是音名查表：
       少一层转换，就少一处能写错的地方。 */
    var PROG = [
      [130.81, 196.00, 246.94, 329.63],   /* C : C3 G3 B3 E4 */
      [110.00, 164.81, 220.00, 261.63],   /* Am: A2 E3 A3 C4 */
      [87.31, 174.61, 220.00, 261.63],    /* F : F2 F3 A3 C4 */
      [98.00, 196.00, 246.94, 293.66]     /* G : G2 G3 B3 D4 */
    ];

    function busNode() {
      var ctx = Sound.ctx();
      if (!ctx) return null;
      if (!bus) {
        bus = ctx.createGain();
        bus.gain.value = VOL;
        bus.connect(Sound.master());
      }
      return bus;
    }

    /* 淡入 / 淡出：直接改 bus 增益，已经排进时间轴的音符会一并被压下，
       所以 stop() 不需要去追那些 oscillator。 */
    function ramp(v, dur) {
      var ctx = Sound.ctx(), b = busNode();
      if (!ctx || !b) return;
      try {
        var t = ctx.currentTime;
        b.gain.cancelScheduledValues(t);
        b.gain.setValueAtTime(b.gain.value, t);
        b.gain.linearRampToValueAtTime(v, t + dur);
      } catch (e) {}
    }

    /* 和声垫：慢起慢落的正弦，过低通，像远处的暖光 */
    function pad(t0, freq, dur, vol) {
      var ctx = Sound.ctx(), b = busNode();
      if (!ctx) return;
      var o = ctx.createOscillator(), g = ctx.createGain(),
          lp = ctx.createBiquadFilter();
      lp.type = "lowpass"; lp.frequency.value = 1200; lp.Q.value = 0.4;
      o.type = "sine";
      o.frequency.value = freq;
      o.detune.value = Math.random() * 10 - 5;   /* 轻微失谐，免得死板 */
      g.gain.setValueAtTime(0.0001, t0);
      g.gain.linearRampToValueAtTime(vol, t0 + dur * 0.4);
      g.gain.linearRampToValueAtTime(0.0001, t0 + dur);
      o.connect(lp); lp.connect(g); g.connect(b);
      try { o.start(t0); o.stop(t0 + dur + 0.05); } catch (e) {}
    }

    /* 铃声：三角波一记轻击，长衰减，像八音盒 */
    function bell(t0, freq, vol) {
      var ctx = Sound.ctx(), b = busNode();
      if (!ctx) return;
      var o = ctx.createOscillator(), g = ctx.createGain();
      o.type = "triangle";
      o.frequency.value = freq;
      g.gain.setValueAtTime(0.0001, t0);
      g.gain.exponentialRampToValueAtTime(vol, t0 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + 1.1);
      o.connect(g); g.connect(b);
      try { o.start(t0); o.stop(t0 + 1.2); } catch (e) {}
    }

    function playBar(t0, i) {
      var ch = PROG[i % PROG.length], k;
      sched.push({ at: t0, chord: ch });
      for (k = 0; k < ch.length; k++) {
        pad(t0, ch[k], BAR * 1.06, k === 0 ? 0.05 : 0.032);
      }
      /* 铃声取和弦音的高八度，落在一拍的整数格上；每小节故意漏掉一格，
         密度有疏有密，听起来才不像节拍器 */
      for (k = 0; k < 4; k++) {
        if ((i + k) % 4 === 3) continue;
        bell(t0 + k * BEAT, ch[(k + 1) % ch.length] * 2, 0.022);
      }
    }

    function schedule() {
      if (!on) return;
      var ctx = Sound.ctx();
      if (!ctx) return;
      while (nextTime < ctx.currentTime + LOOKAHEAD) {
        playBar(nextTime, bar);
        nextTime += BAR;
        bar += 1;
      }
    }

    function runScheduler() {
      if (timer) return;
      var ctx = Sound.ctx();
      if (!ctx) return;
      nextTime = ctx.currentTime + 0.1;
      timer = window.setInterval(schedule, TICK);
      schedule();
    }

    function stopScheduler() {
      if (timer) { window.clearInterval(timer); timer = null; }
    }

    /* 丢掉已经放完的小节，让 sched[0] 始终是"正在响"的那一小节 */
    function currentBar() {
      var ctx = Sound.ctx();
      if (!ctx || !sched.length) return null;
      var now = ctx.currentTime;
      while (sched.length > 1 && sched[0].at + BAR <= now) sched.shift();
      return sched[0];
    }

    return {
      isOn: function () { return on; },
      /* ---- 下面三个是给提示音用的：提示音不再自带音高与时钟，
         而是**跟配乐同和弦、同网格**（见 Beat 模块的注释） ---- */
      chord: function () {
        var b = currentBar();
        return b ? b.chord : PROG[0];
      },
      beatSec: function () { return BEAT; },
      /* 距离音乐网格上的"下一拍"还有多少秒 */
      toNextBeat: function () {
        var ctx = Sound.ctx(), b = currentBar();
        if (!ctx || !b) return 0;
        var now = ctx.currentTime;
        var t = b.at + (Math.floor((now - b.at) / BEAT) + 1) * BEAT;
        return Math.max(0, t - now);
      },
      start: function () {
        if (on) return true;
        if (!Sound.ctx()) return false;
        on = true;
        bar = 0;
        sched.length = 0;
        ramp(VOL, 1.4);
        runScheduler();
        return true;
      },
      stop: function () {
        if (!on) return false;
        on = false;
        stopScheduler();
        ramp(0.0001, 0.5);
        return false;
      },
      /* 切后台只停调度、不动开关：回来时从当前时刻接着排，不补播 */
      pause: function () { if (on) stopScheduler(); },
      resume: function () { if (on) runScheduler(); }
    };
  })();

  /* 声音是"一路开关"：用户心里的♪只有开与关，不想分辨提示音和配乐。 */
  function soundEnabled() { return Beat.isOn(); }

  function prefersSound() {
    try { return localStorage.getItem("mcdwrapped.sound") === "1"; }
    catch (e) { return false; }
  }

  /* 用户**明确关过**声音。与「没表过态」不同——前者是拒绝，后者只是默认。 */
  function soundRefused() {
    try { return localStorage.getItem("mcdwrapped.sound") === "0"; }
    catch (e) { return false; }
  }

  function syncSoundButtons(on) {
    ["btnSound", "btnMusicCover"].forEach(function (id) {
      var el = document.getElementById(id);
      if (!el) return;
      el.classList.toggle("off", !on);
      el.setAttribute("aria-pressed", on ? "true" : "false");
      if (id === "btnMusicCover") {
        el.textContent = on ? "♪ 配乐已开" : "♪ 开启配乐";
      }
    });
  }

  function setSound(want) {
    if (want) { Beat.on(); Music.start(); } else { Beat.off(); Music.stop(); }
    try { localStorage.setItem("mcdwrapped.sound", want ? "1" : "0"); } catch (e) {}
    syncSoundButtons(want);
    return want;
  }

  /* ============================================================ 数字滚动 */
  function countUp(el) {
    var target = parseFloat(el.getAttribute("data-count"));
    var prefix = el.getAttribute("data-prefix") || "";
    var suffix = el.getAttribute("data-suffix") || "";
    var dec = parseInt(el.getAttribute("data-decimals") || "0", 10);
    var group = el.getAttribute("data-group") !== "0";

    function render(v) {
      var s = dec > 0 ? v.toFixed(dec) : String(Math.round(v));
      if (group && dec === 0) s = s.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
      el.textContent = prefix + s + suffix;
    }
    if (isNaN(target)) { render(0); return; }
    if (!motionOn) { render(target); return; }

    var dur = parseInt(el.getAttribute("data-count-dur") || "1250", 10);
    var t0 = null;
    el.textContent = prefix + (dec > 0 ? (0).toFixed(dec) : "0") + suffix;
    /* 保险：动画若因标签被节流而没跑完，2 秒后强制落到真值，
       避免用户长时间盯着一个 0。 */
    var guard = window.setTimeout(function () { render(target); }, dur + 900);
    function tick(ts) {
      if (t0 === null) t0 = ts;
      var p = Math.min(1, (ts - t0) / dur);
      var eased = 1 - Math.pow(1 - p, 4);
      render(target * eased);
      if (p < 1) requestAnimationFrame(tick);
      else { window.clearTimeout(guard); render(target); }
    }
    requestAnimationFrame(tick);
  }
  function countUpInstant(el) {
    if (motionOn) return;           /* 动效开启时留给动画 */
    el.textContent = (el.getAttribute("data-prefix") || "") +
      el.getAttribute("data-count") + (el.getAttribute("data-suffix") || "");
  }

  /* ============================================================ 图表准备 */
  function primePath(path) {
    try {
      var len = path.getTotalLength();
      if (len && isFinite(len)) {
        path.style.setProperty("--len", len);
        path.style.strokeDasharray = len;
        path.style.strokeDashoffset = len;
      }
    } catch (e) {}
  }
  /* 环形图：给每段算好「自己的起点」，动画只负责把长度从 0 拉满。
     起点是**累加长度**（不是 circ - len）——后者会让四段的终点落在同一个
     dashoffset 上，于是全部从 12 点开始画、叠成一坨，见 deck.css 的注释。 */
  function primeDonut(svg) {
    var segs = svg.querySelectorAll(".donut-seg");
    var sum = 0;
    Array.prototype.forEach.call(segs, function (s) {
      sum += parseFloat(s.getAttribute("data-len") || "0");
    });
    var start = 0;
    Array.prototype.forEach.call(segs, function (s) {
      var len = parseFloat(s.getAttribute("data-len") || "0");
      var circ = parseFloat(s.getAttribute("data-circ") || "0") || sum;
      s.style.setProperty("--len", len);
      s.style.setProperty("--circ", circ);
      s.style.setProperty("--start", -start);
      start += len;
    });
  }
  function prepare(scene) {
    Array.prototype.forEach.call(
      scene.querySelectorAll('[data-anim="draw"]'), primePath);
    Array.prototype.forEach.call(
      scene.querySelectorAll("svg[data-donut]"), primeDonut);
  }

  /* ============================================================ 逐步演出 */

  /* 把一屏的元素按 data-beat 分组。没有 data-beat 的，按 data-anim-delay
     排序后每 2 个一组合并成一拍（兼容旧场景）。 */
  function buildBeats(scene) {
    var els = Array.prototype.slice.call(scene.querySelectorAll("[data-anim]"));
    var groups = {};
    var hasBeat = false;
    els.forEach(function (el) {
      var raw = el.getAttribute("data-beat");
      if (raw !== null) hasBeat = true;
    });
    if (hasBeat) {
      els.forEach(function (el) {
        var b = parseInt(el.getAttribute("data-beat") || "0", 10);
        (groups[b] = groups[b] || []).push(el);
      });
    } else {
      els.map(function (el, i) { return { el: el, i: i }; })
        .sort(function (a, b) {
          return (parseInt(a.el.getAttribute("data-anim-delay") || "0", 10) || a.i * 60)
            - (parseInt(b.el.getAttribute("data-anim-delay") || "0", 10) || b.i * 60);
        })
        .forEach(function (o, k) {
          var b = Math.floor(k / 2);
          (groups[b] = groups[b] || []).push(o.el);
        });
    }
    return Object.keys(groups)
      .map(function (k) { return parseInt(k, 10); })
      .sort(function (a, b) { return a - b; })
      .map(function (k) { return groups[k]; });
  }

  /* 播放一拍（数组里的元素同时入场） */
  function playBeat(list) {
    list.forEach(function (el) {
      el.classList.add("anim-in");
      var d = el.getAttribute("data-anim-delay");
      if (d) el.style.setProperty("--delay", d + "ms");
    });
    /* 这一拍里的数字与图表跟着启动 */
    list.forEach(function (el) {
      if (el.hasAttribute("data-count")) countUp(el);
      if (el.getAttribute("data-anim") === "draw") primePath(el);
      Array.prototype.forEach.call(
        el.querySelectorAll ? el.querySelectorAll("[data-count]") : [], countUp);
    });
    watchdog(list);
  }

  /* 看门狗：动画理应结束后若仍不可见（后台标签节流 / 动画被禁用 /
     浏览器卡顿导致 fill-mode 停在 0），强制补一次"硬显示"，
     保证内容永远不会白屏。 */
  function watchdog(list) {
    var ms = 1400;
    window.setTimeout(function () {
      list.forEach(function (el) {
        var op = parseFloat(window.getComputedStyle(el).opacity);
        if (!isNaN(op) && op < 0.02) {
          el.classList.add("anim-done");
        }
      });
    }, ms);
  }

  /* 一次性把本屏全部显示（跳过/加速/reduced-motion） */
  function revealAll(scene) {
    stopBeats();
    /* 先补一次 prepare：这条路可能不经过 startBeats，缺了它 --len / --circ
       就是空的，环形扇区会退化成整圈实线（dasharray 取到非法值 = 不虚化）。 */
    prepare(scene);
    scene.classList.add("anim");
    Array.prototype.forEach.call(scene.querySelectorAll("[data-anim]"), function (el) {
      el.classList.add("anim-in");
    });
    Array.prototype.forEach.call(scene.querySelectorAll("[data-count]"), function (el) {
      if (motionOn) countUp(el);
      else {
        el.textContent = (el.getAttribute("data-prefix") || "") +
          el.getAttribute("data-count") + (el.getAttribute("data-suffix") || "");
      }
    });
    /* 环形扇区：跳过生长动画，直接写死「已完成」的 dasharray */
    Array.prototype.forEach.call(scene.querySelectorAll(".donut-seg"), function (s) {
      s.style.transition = "none";
      s.style.strokeDasharray = (s.getAttribute("data-len") || "0") + " " +
        s.style.getPropertyValue("--circ");
    });
    Array.prototype.forEach.call(
      scene.querySelectorAll('[data-anim="draw"]'), function (p) {
        p.style.strokeDashoffset = 0;
      });
  }

  function stopBeats() {
    if (beatTimer) { window.clearTimeout(beatTimer); beatTimer = null; }
    playing = false;
    if (cue) cue.classList.remove("show");
  }

  /* 启动本屏的逐步演出 */
  function startBeats(scene, delay) {
    stopBeats();
    prepare(scene);
    beats = buildBeats(scene);
    beatAt = 0;

    if (!motionOn || !beats.length) {
      revealAll(scene);
      return;
    }

    scene.classList.add("anim");
    playing = true;
    if (cue) cue.classList.add("show");

    function nextBeat() {
      if (beatAt >= beats.length) { finishBeats(); return; }
      playBeat(beats[beatAt]);
      Beat.beat(beatAt);
      beatAt += 1;
      beatTimer = window.setTimeout(nextBeat, beatGapMs());
    }
    beatTimer = window.setTimeout(nextBeat, delay == null ? FIRST_GAP : delay);
  }

  function finishBeats() {
    if (beatTimer) { window.clearTimeout(beatTimer); beatTimer = null; }
    playing = false;
    if (cue) cue.classList.remove("show");
  }

  /* 用户想「加速」：还有剩余节拍就全放出来；否则返回 false（可以翻页） */
  function accelerate() {
    var scene = scenes[index];
    if (!playing) return false;
    revealAll(scene);
    return true;
  }

  /* ============================================================ 转场 */
  function layout() {
    scenes.forEach(function (s, i) {
      s.style.transform = "translate3d(0," + (i * 100) + "%,0)";
    });
  }

  function goto(n, opts) {
    opts = opts || {};
    n = Math.max(0, Math.min(total - 1, n));
    if (n === index && !opts.force) return;

    stopBeats();
    index = n;
    track.style.transform = "translate3d(0," + (-index * 100) + "%,0)";
    paint();

    var scene = scenes[index];
    seedParticles(scene);
    Beat.enter();
    if (!visited[index] || opts.replay) {
      visited[index] = true;
      /* 等位移开始后再播，观感上是「滑入即生长」 */
      var delay = motionOn ? (opts.replay ? 60 : 300) : 0;
      if (opts.replay) { resetAnimations(scene); }
      /* firstBeatGapMs() 要在这里面求值：它读的是音频时钟的"当前时刻"，
         提前算出来会因为 slide 的 300ms 延迟而失准。 */
      window.setTimeout(function () {
        startBeats(scene, firstBeatGapMs());
      }, delay);
    }
  }

  function paint() {
    var i = index;
    scenes.forEach(function (s, k) {
      var on = (k === i);
      s.classList.toggle("active", on);
      s.setAttribute("aria-hidden", on ? "false" : "true");
      /* 元素级视差：告诉每层「你离当前屏还有几屏」，
         CSS 据此给背景与内容不同的位移，转场时产生纵深。 */
      s.style.setProperty("--par", String(k - i));
    });
    if (bar) bar.style.width = ((i + 1) / total * 100) + "%";
    if (chapter && scenes[i].dataset.chapterName) {
      chapter.textContent = scenes[i].dataset.chapterName;
    }
    if (rail) {
      Array.prototype.forEach.call(rail.children, function (b, k) {
        b.classList.toggle("on", k === i);
        b.setAttribute("aria-current", k === i ? "true" : "false");
      });
    }
    if (hint) hint.classList.toggle("hide", i > 0);
  }

  /* 统一的「前进」：正在演出则加速，否则翻页 */
  function advance(dir) {
    dir = dir || 1;
    if (accelerate()) return;
    goto(index + dir);
  }

  function resetAnimations(scene) {
    scene.classList.remove("anim");
    Array.prototype.forEach.call(scene.querySelectorAll("[data-anim]"), function (el) {
      el.classList.remove("anim-in");
    });
    Array.prototype.forEach.call(
      scene.querySelectorAll('[data-anim="draw"]'), function (el) {
        var len = parseInt(el.getAttribute("--len") || 0, 10);
        if (!len) { try { len = el.getTotalLength(); } catch (e) { len = 0; } }
        if (len) el.style.strokeDashoffset = len;
      });
    Array.prototype.forEach.call(scene.querySelectorAll("[data-count]"), function (el) {
      el.textContent = (el.getAttribute("data-prefix") || "") + "0" +
        (el.getAttribute("data-suffix") || "");
    });
    /* 环形扇区复位：清掉 revealAll 留下的行内样式，交回 CSS
       （html.deck-ready .donut-seg 的 dasharray 会回到 0，即"还没长出来"） */
    Array.prototype.forEach.call(scene.querySelectorAll(".donut-seg"), function (s) {
      s.style.transition = "";
      s.style.strokeDasharray = "";
    });
  }

  /* ============================================================ 输入 */
  /* 滚轮：累积阈值，避免触控板惯性一次跳多屏 */
  var wheelAcc = 0, wheelLock = false;
  stage.addEventListener("wheel", function (e) {
    var t = e.target;
    if (t && t.closest && t.closest("[data-scrollable]")) return;
    e.preventDefault();
    if (wheelLock) return;
    wheelAcc += e.deltaY;
    var TH = 46;
    if (wheelAcc > TH) {
      wheelAcc = 0; wheelLock = true; advance(1);
    } else if (wheelAcc < -TH) {
      wheelAcc = 0; wheelLock = true; advance(-1);
    }
    window.setTimeout(function () { wheelLock = false; }, 620);
  }, { passive: false });

  /* 点击空白处 = 加速 / 翻页 */
  stage.addEventListener("click", function (e) {
    var t = e.target;
    if (t && t.closest && t.closest("button,a,[data-scrollable]")) return;
    advance(1);
  });

  /* 键盘 */
  document.addEventListener("keydown", function (e) {
    var k = e.key;
    if (k === "ArrowDown" || k === "PageDown" || k === " ") {
      e.preventDefault(); advance(1);
    } else if (k === "ArrowUp" || k === "PageUp") {
      e.preventDefault(); advance(-1);
    } else if (k === "Home") { e.preventDefault(); goto(0); }
    else if (k === "End") { e.preventDefault(); goto(total - 1); }
    else if (k === "r" || k === "R") { replay(); }
  });

  /* 触摸滑动 */
  var ts = null;
  stage.addEventListener("touchstart", function (e) {
    if (e.touches.length !== 1) return;
    ts = { y: e.touches[0].clientY, x: e.touches[0].clientX };
  }, { passive: true });
  stage.addEventListener("touchend", function (e) {
    if (!ts) return;
    var t = e.changedTouches[0];
    var dy = ts.y - t.clientY;
    var dx = ts.x - t.clientX;
    /* 纵向意图明显才翻屏，横向留给浏览器 */
    if (Math.abs(dy) > 48 && Math.abs(dy) > Math.abs(dx) * 1.3) {
      advance(dy > 0 ? 1 : -1);
    } else if (Math.abs(dy) < 12 && Math.abs(dx) < 12) {
      advance(1);            /* 轻点 = 加速 */
    }
    ts = null;
  }, { passive: true });

  /* ============================================================ 控制 */
  function replay() {
    var scene = scenes[index];
    resetAnimations(scene);
    window.setTimeout(function () { startBeats(scene, 40); }, 40);
  }
  function toggleMotion() {
    motionOn = !motionOn;
    document.documentElement.classList.toggle("motion-off", !motionOn);
    var bm = document.getElementById("btnMotion");
    if (bm) bm.classList.toggle("off", !motionOn);
    if (motionOn) { replay(); }
    else { revealAll(scenes[index]); }
    try { localStorage.setItem("mcdwrapped.motion", motionOn ? "1" : "0"); } catch (e) {}
  }

  /* ============================================================ 分享卡片
     年度报告最后一定要能「发出去」。这里用 canvas 画一张竖版年度名片并导出 PNG：
     - 不依赖 html2canvas 之类的库（零外链）；
     - 数据取自内联的 #mcwData，不额外请求；
     - 品牌色从当前主题的 CSS 变量读，明暗主题导出的是各自的配色。 */
  function toast(msg) {
    var t = document.createElement("div");
    t.className = "toast";
    t.textContent = msg;
    document.body.appendChild(t);
    window.setTimeout(function () { t.classList.add("show"); }, 16);
    window.setTimeout(function () {
      t.classList.remove("show");
      window.setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 320);
    }, 2200);
  }

  function buildPoster() {
    var raw = document.getElementById("mcwData");
    var d = {};
    if (raw) { try { d = JSON.parse(raw.textContent || "{}"); } catch (e) { d = {}; } }

    var W = 750, H = 1334;
    var cv = document.createElement("canvas");
    cv.width = W; cv.height = H;
    var g = cv.getContext("2d");
    if (!g) { toast("当前浏览器不支持导出"); return; }

    var cs = window.getComputedStyle(document.documentElement);
    function v(name, fb) { return (cs.getPropertyValue(name) || "").trim() || fb; }
    var GOLD = v("--arch", "#FFC72C");
    var RED = v("--arch-2", "#DA291C");
    var BG = v("--bg", "#17110C");
    var FG = v("--text", "#FFF6E5");
    var MUTED = v("--muted", "#CBBBA4");
    var FONT = '-apple-system,BlinkMacSystemFont,"PingFang SC",'
      + '"Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif';

    function txt(s, x, y, size, color, weight, align) {
      g.font = (weight || 400) + " " + size + "px " + FONT;
      g.fillStyle = color;
      g.textAlign = align || "left";
      g.textBaseline = "alphabetic";
      g.fillText(s, x, y);
    }
    function money(n) {
      return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    }

    /* 底 + 顶部暖光 */
    g.fillStyle = BG; g.fillRect(0, 0, W, H);
    var rg = g.createRadialGradient(W / 2, 130, 0, W / 2, 130, 640);
    rg.addColorStop(0, "rgba(255,199,44,.22)");
    rg.addColorStop(1, "rgba(255,199,44,0)");
    g.fillStyle = rg; g.fillRect(0, 0, W, 740);

    /* 拱门：品牌形状母题 */
    g.globalAlpha = .32;
    g.strokeStyle = GOLD; g.lineWidth = 30; g.lineCap = "round";
    g.beginPath(); g.arc(W / 2, 470, 290, Math.PI, 0); g.stroke();
    g.globalAlpha = .16;
    g.strokeStyle = RED; g.lineWidth = 14;
    g.beginPath(); g.arc(W / 2, 470, 232, Math.PI, 0); g.stroke();
    g.globalAlpha = 1;

    /* 页眉 */
    txt("M c W r a p p e d", W / 2, 132, 30, GOLD, 900, "center");
    txt(String(d.year || ""), W / 2, 246, 96, FG, 900, "center");
    if (d.span) txt(String(d.span), W / 2, 290, 22, MUTED, 600, "center");

    /* 主角数字：订单数 */
    txt("全年订单", W / 2, 470, 26, MUTED, 700, "center");
    txt(money(d.orders || 0), W / 2, 616, 172, GOLD, 900, "center");
    txt("次", W / 2, 664, 28, MUTED, 700, "center");

    /* 三格数据 */
    var rowY = 790, colW = W / 3;
    var cells = [
      ["总花费", "¥" + money(d.spend || 0)],
      ["总热量", money(d.calories || 0) + " kcal"],
      ["客单价", "¥" + money(d.avg || 0)]
    ];
    cells.forEach(function (c, i) {
      var x = colW * i + colW / 2;
      txt(c[0], x, rowY, 24, MUTED, 700, "center");
      txt(c[1], x, rowY + 52, 40, FG, 900, "center");
    });
    g.strokeStyle = "rgba(255,255,255,.10)"; g.lineWidth = 2;
    g.beginPath(); g.moveTo(70, rowY + 92); g.lineTo(W - 70, rowY + 92); g.stroke();

    /* 人格 + 心头好 */
    if (d.persona) txt(String(d.persona), W / 2, 940, 52, FG, 900, "center");
    if (d.item) {
      txt("最爱：" + String(d.item) + " ×" + (d.itemCount || 0),
          W / 2, 1000, 28, GOLD, 800, "center");
    }
    if (d.store) {
      txt("主场门店：" + String(d.store), W / 2, 1044, 26, MUTED, 700, "center");
    }

    /* 页脚：项目名 + 数据诚实红线——演示数据必须标出来。
       名字由 motion.py 从 config.APP_* 注入（锚点在文件顶部有说明），
       分享卡片与报告本体印的是同一个名字。 */
    txt("__APP_NAME__", W / 2, 1214, 28, GOLD, 900, "center");
    txt("__APP_SUBTITLE__", W / 2, 1250, 20, MUTED, 700, "center");
    txt(d.demo ? "演示数据（非真实订单）" : "数据来源：麦当劳 MCP",
        W / 2, 1292, 20, MUTED, 600, "center");

    function save() {
      try {
        if (cv.toBlob) {
          cv.toBlob(function (blob) {
            if (!blob) { toast("导出失败"); return; }
            var url = URL.createObjectURL(blob);
            var a = document.createElement("a");
            a.href = url;
            a.download = "McWrapped-" + (d.year || "report") + ".png";
            document.body.appendChild(a);
            a.click();
            a.parentNode.removeChild(a);
            window.setTimeout(function () { URL.revokeObjectURL(url); }, 5000);
            toast("已生成分享卡片");
          }, "image/png");
        } else {
          /* 老浏览器没有 toBlob：退到 dataURL 并在新窗口里用 DOM 建图
             （不拼 HTML 字符串，避免产物里出现标签字面量） */
          var w = window.open();
          if (!w) { toast("导出失败"); return; }
          var im = w.document.createElement("img");
          im.src = cv.toDataURL("image/png");
          im.style.width = "100%";
          w.document.body.style.margin = "0";
          w.document.body.appendChild(im);
          toast("已在新窗口打开");
        }
      } catch (e) { toast("导出失败"); }
    }
    save();
  }

  /* ============================================================ 绑定 */
  ["btnTheme", "btnThemeTop"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) el.addEventListener("click", toggleTheme);
  });
  ["btnReplay", "btnReplayEnd"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) el.addEventListener("click", replay);
  });
  var bm = document.getElementById("btnMotion");
  if (bm) bm.addEventListener("click", toggleMotion);
  var bt = document.getElementById("btnPrint");
  if (bt) bt.addEventListener("click", function () { window.print(); });
  /* 声音开关：HUD 的 ♪ 与封面上的入口是同一个状态，两处按钮一起同步 */
  ["btnSound", "btnMusicCover"].forEach(function (id) {
    var el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("click", function (e) {
      e.stopPropagation();
      var want = !soundEnabled();
      setSound(want);
      toast(want ? "配乐已开 ♪" : "配乐已关");
    });
  });
  ["btnPoster", "btnPosterEnd"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) el.addEventListener("click", function (e) { e.stopPropagation(); buildPoster(); });
  });

  /* 开始按钮：点「翻开账本」= 同意进入完整体验，配乐随之开始
     （浏览器也因为这是用户手势才放行）。唯一例外是用户此前**明确关过**声音，
     那是拒绝信号——不能因为换了个入口就把它默默翻回来。 */
  var sb = document.getElementById("startBtn");
  if (sb) sb.addEventListener("click", function (e) {
    e.stopPropagation();
    if (!soundEnabled() && !soundRefused()) setSound(true);
    goto(index + 1);
  });

  /* 标签回到前台：若本屏仍在"逐步"中，补一次硬显示，避免后台节流
     把动画冻在 opacity:0 的中间态。 */
  document.addEventListener("visibilitychange", function () {
    /* 后台标签不该继续烧 rAF */
    if (document.visibilityState !== "visible") {
      FX.stop();
      Music.pause();      /* 停调度：后台定时器节流会把音符堆成一串爆音 */
      Sound.release();    /* 挂起整条音频总线，省电 */
      return;
    }
    Music.resume();
    if (motionOn) seedParticles(scenes[index]);
    if (playing) {
      var s = scenes[index];
      Array.prototype.forEach.call(
        s.querySelectorAll("[data-anim].anim-in"), function (el) {
          var op = parseFloat(window.getComputedStyle(el).opacity);
          if (!isNaN(op) && op < 0.02) el.classList.add("anim-done");
        });
    }
  });

  /* 侧边导轨 */
  if (rail) {
    scenes.forEach(function (s, i) {
      var b = document.createElement("button");
      b.className = "rail-btn";
      b.type = "button";
      b.setAttribute("aria-label",
        "第 " + (i + 1) + " 屏：" + (s.dataset.chapterName || ""));
      b.addEventListener("click", function () { goto(i); });
      rail.appendChild(b);
    });
  }

  if (mqReduce && mqReduce.addEventListener) {
    mqReduce.addEventListener("change", function (e) {
      if (e.matches) { motionOn = false;
        document.documentElement.classList.add("motion-off");
        var b2 = document.getElementById("btnMotion");
        if (b2) b2.classList.add("off");
        revealAll(scenes[index]);
      }
    });
  }

  /* ============================================================ 启动 */
  try {
    var savedTheme = localStorage.getItem("mcdwrapped.theme");
    if (savedTheme && THEMES[savedTheme]) applyTheme(savedTheme);
    var savedMotion = localStorage.getItem("mcdwrapped.motion");
    if (savedMotion === "0") motionOn = false;
    else if (savedMotion === "1") motionOn = true;
  } catch (e) {}
  if (!motionOn) {
    document.documentElement.classList.add("motion-off");
    var bmEl = document.getElementById("btnMotion");
    if (bmEl) bmEl.classList.add("off");
  }
  /* 声音默认关：不请自来的声音最招人烦，而且浏览器本来也要手势才允许播。
     只有用户上次明确开过，才在**第一次手势**到来时自动恢复——
     这样既尊重了上次的选择，又不会在没有交互的页面上被浏览器静默拦截。 */
  syncSoundButtons(false);
  if (prefersSound()) {
    var kickSound = function () {
      document.removeEventListener("pointerdown", kickSound);
      document.removeEventListener("keydown", kickSound);
      document.removeEventListener("wheel", kickSound);
      setSound(true);
    };
    document.addEventListener("pointerdown", kickSound);
    document.addEventListener("keydown", kickSound);
    document.addEventListener("wheel", kickSound);
  }

  layout();
  paint();
  seedParticles(scenes[0]);
  visited[0] = true;
  window.setTimeout(function () { startBeats(scenes[0], motionOn ? 420 : 0); }, 60);

  hintTimer = window.setTimeout(function () {
    if (hint) hint.classList.add("hide");
  }, 6000);

  /* 对外 API（便于自动化与人机调试） */
  window.McWrapped = {
    goto: goto,
    next: function () { advance(1); },
    prev: function () { advance(-1); },
    replay: replay,
    reset: function () { goto(0); },
    revealAll: function () { revealAll(scenes[index]); },
    isPlaying: function () { return playing; },
    poster: buildPoster,
    sound: function () { return soundEnabled(); },
    toggleSound: setSound,
    music: function () { return Music.isOn(); },
    /* 供自动化与调试读取：音高与节拍是否真的来自配乐（而不是各写一套） */
    audio: function () {
      return {
        on: Music.isOn(),
        chord: Music.chord(),
        beatSec: Math.round(Music.beatSec() * 1000),
        toNextBeat: Math.round(Music.toNextBeat() * 1000),
        gap: beatGapMs(),
        firstGap: firstBeatGapMs()
      };
    },
    beat: function () { return { at: beatAt, of: beats.length }; }
  };
})();
